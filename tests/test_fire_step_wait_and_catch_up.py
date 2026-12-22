"""The calls a program makes on a net it holds: ``fire`` and ``step``
return at launch, the net changes only inside a call, and ``wait`` and ``catch_up`` land
what has returned. A firing's handle carries its outcome; the thread limit holds
for every way of launching; a firing by name that cannot launch is refused with the
reason; and the hold is the nets' own state.

Transition functions on threads are gated by ``threading.Event`` so that every order a
test checks is fixed by the gates, never by timing."""

import asyncio
import datetime
import gc
import threading
import weakref
from fractions import Fraction

import pytest

from petritype import (
    Arcs,
    Added,
    Clock,
    CarrierBusyError,
    ControlSpec,
    Counts,
    ExecutionMode,
    Extend,
    Firable,
    FiringInfo,
    FunctionStillRunningError,
    FiringCounts,
    Firing,
    FiringOutcome,
    Landed,
    Launched,
    ManualTime,
    NestedNets,
    Net,
    NetHeldError,
    NetOperations,
    NotEnabledError,
    OutrankedError,
    PathStep,
    Place,
    RunContext,
    Runner,
    SubnetPlace,
    SwitchOff,
    ThreadUnavailableError,
    TimedOutError,
    TokensBeingReadError,
    Transition,
    TransitionFailedError,
    TransitionStatuses,
    UnknownTransitionError,
    WaitingForThreadError,
    apply_control,
)
from petritype.core.events import Resynced
from petritype.core.net_components import ThreadLimits

construct = NetOperations.build


class Gate:
    """A transition function on a thread that waits for ``open``, saying ``started``
    as it starts and ``returned`` as it returns."""

    def __init__(self) -> None:
        self.open = threading.Event()
        self.started = threading.Event()
        self.returned = threading.Event()

    def function(self, x: int) -> int:
        self.started.set()
        try:
            if not self.open.wait(5):
                raise TimeoutError("the gate never opened")
            return x * 10
        finally:
            self.returned.set()


def lane(function, tokens=(1,), *, inline: bool = False, auto_concurrency: int = 1, **settings) -> Net:
    return construct([
        Place("In", int, list(tokens)),
        Place("Out", int),
        Transition("Work", function, inline=inline, auto_concurrency=auto_concurrency,
                   inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], **settings)


def double(x: int) -> int:
    return x * 2


async def turns_until(condition, turns: int = 2000) -> None:
    """A turn of the loop at a time until ``condition`` holds: for a transition
    function on a thread, which runs beside the loop."""
    for _ in range(turns):
        if condition():
            return
        await asyncio.sleep(0.001)
    raise AssertionError("the condition never held")


# --- A. the calls ---------------------------------------------------------------------------------


class TestTheCalls:

    @pytest.mark.asyncio
    async def test_a_fire_returns_at_launch_and_the_result_waits_with_the_net_until_a_call_lands_it(self):
        """Rules 1, 9 and 10: the transition function runs on; once it returns its result
        waits with the net, which no thread of the library changes, until ``catch_up``
        lands it."""
        gate = Gate()
        net = lane(gate.function)
        firing = await NetOperations.fire(net, "Work")
        assert isinstance(firing, Firing)
        assert (firing.id, firing.transition, firing.path, firing.outcome) == (1, "Work", (), None)
        assert net.in_flight == {"Work"} and net.place("In").tokens == []
        gate.open.set()
        await asyncio.to_thread(gate.returned.wait, 5)
        assert net.place("Out").tokens == [] and firing.outcome is None, "nothing lands outside a call"
        assert await NetOperations.catch_up(net) == [firing]
        outcome = firing.outcome
        assert isinstance(outcome, FiringOutcome) and outcome.landed and outcome.error is None
        assert [(token.arc, token.place) for token in outcome.produced] == [("y", "Out")]
        assert net.place("Out").tokens == [10] and net.in_flight == set()

    @pytest.mark.asyncio
    async def test_the_net_keeps_nothing_for_a_firing_that_has_ended(self):
        """Rule 10: the outcome lives with the handle, so one dropped leaves nothing."""
        net = lane(double)
        firing = await NetOperations.fire(net, "Work", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        held = weakref.ref(firing)
        del firing
        gc.collect()
        assert held() is None, "the net kept the handle of a firing that ended"

    @pytest.mark.asyncio
    async def test_a_fire_naming_none_hands_back_none_when_nothing_could_fire(self):
        net = lane(double, tokens=())
        assert await NetOperations.fire(net) is None
        assert await NetOperations.step(net) == []

    @pytest.mark.asyncio
    async def test_an_inline_transition_function_lands_before_a_fire_returns(self):
        """Rule 12."""
        net = lane(double, inline=True)
        firing = await NetOperations.fire(net)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert net.place("Out").tokens == [2]

    @pytest.mark.asyncio
    async def test_a_step_launches_a_maximal_step_and_lands_inline_results_after_its_last_launch(self):
        """Rules 3 and 12: every firing that can start, nothing landing while it launches."""
        net = lane(double, tokens=(1, 2, 3), inline=True, auto_concurrency=3, record_events=True)
        firings = await NetOperations.step(net)
        assert [firing.id for firing in firings] == [1, 2, 3]
        assert all(firing.outcome is not None and firing.outcome.landed for firing in firings)
        assert [type(event).__name__ for event in net.drain_events()] == ["Launched"] * 3 + ["Landed"] * 3
        assert net.place("Out").tokens == [2, 4, 6]

    @pytest.mark.asyncio
    async def test_a_step_launches_nothing_in_the_nets_inside(self):
        """Rule 3: a net whose own transitions have nothing to fire answers a step with
        nothing, while its subnet could fire; a fire naming none reaches it (rule 2)."""
        inner = lane(double, inline=True)
        outer = construct([SubnetPlace("Room", inner)])
        assert await NetOperations.step(outer) == []
        firing = await NetOperations.fire(outer)
        assert firing is not None and firing.path == (PathStep("Room"),) and firing.transition == "Work"
        assert firing.outcome is not None and firing.outcome.landed, "launched, run and landed within the call"
        assert inner.place("Out").tokens == [2]

    @pytest.mark.asyncio
    async def test_wait_lands_whatever_returns_meanwhile_and_answers_at_once_for_one_that_ended(self):
        """Rule 4: ``wait`` blocks for the firings given, landing the others that return."""
        first, second = Gate(), Gate()
        net = construct([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("First", first.function, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")]),
            Transition("Second", second.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ])
        one = await NetOperations.fire(net, "First")
        two = await NetOperations.fire(net, "Second")
        assert one is not None and two is not None
        first.open.set()
        await asyncio.to_thread(first.returned.wait, 5)
        second.open.set()
        [outcome] = await NetOperations.wait(net, [two])
        assert outcome.landed and one.outcome is not None and one.outcome.landed, "the first landed meanwhile"
        assert net.place("Out").tokens == [10, 20], "in the order launched"
        assert await NetOperations.wait(net, [one, two]) == [one.outcome, two.outcome], "at once"

    @pytest.mark.asyncio
    async def test_a_failure_is_the_outcome_with_its_kind_and_error(self):
        def refuse(x: int) -> int:
            raise ValueError("no")

        net = lane(refuse)
        firing = await NetOperations.fire(net, "Work", wait=True)
        assert firing is not None
        outcome = firing.outcome
        assert outcome is not None and not outcome.landed and outcome.kind == "transition_function"
        assert isinstance(outcome.error, TransitionFailedError) and isinstance(outcome.error.__cause__, ValueError)
        assert net.place("In").tokens == [1], "its token back"

    @pytest.mark.asyncio
    async def test_catch_up_does_not_block(self):
        """Rule 5."""
        gate = Gate()
        net = lane(gate.function)
        firing = await NetOperations.fire(net, "Work")
        assert await NetOperations.catch_up(net) == [] and firing is not None and firing.outcome is None
        gate.open.set()
        await NetOperations.wait(net, [firing])

    def test_a_fire_under_one_loop_is_waited_for_under_another(self):
        """Rule 14: a transition function on a thread hands its result to the net, not to a loop."""
        net = lane(double)
        firing = asyncio.run(NetOperations.fire(net, "Work"))
        assert firing is not None
        [outcome] = asyncio.run(NetOperations.wait(net, [firing]))
        assert outcome.landed and net.place("Out").tokens == [2]

    def test_an_async_transition_function_whose_loop_closes_first_is_cancelled_and_its_tokens_go_back(self):
        """Rule 14."""
        async def slow(x: int) -> int:
            await asyncio.sleep(60)
            return x

        net = lane(slow, record_events=True)
        firing = asyncio.run(NetOperations.fire(net, "Work"))
        assert firing is not None and firing.outcome is None
        assert asyncio.run(NetOperations.catch_up(net)) == [firing]
        assert firing.outcome is not None and firing.outcome.kind == "cancelled"
        assert net.place("In").tokens == [1]
        assert FiringCounts.of_transition(net, "Work") == Counts(reserved=1, launched=1, failed=1)

    def test_an_async_transition_function_needs_a_running_loop_to_launch(self):
        async def function(x: int) -> int:
            return x

        net = lane(function)
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(apply_control(ctx, ControlSpec.fire("Work", "Work"), None))
        with pytest.raises(RuntimeError, match="none is running"):
            Runner.drain_inbox(ctx)
        assert net.place("In").tokens == [1] and FiringCounts.of_net(net) == Counts()

    @pytest.mark.asyncio
    async def test_a_limit_that_passes_is_noticed_at_the_next_call_and_read_from_the_clock_on_time(self):
        """Rule 11: no timer of the library's own fails the firing; a call does, and the
        transition function reads ``abandoned`` from the clock as soon as its limit has
        passed. Real time is moved past the limit by hand once the transition function
        has begun: a transition function that has not begun by then never runs."""
        seen: list[bool] = []
        begun, past = threading.Event(), threading.Event()
        source = ManualTime(datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc))

        def overrun(x: int, firing: FiringInfo) -> int:
            begun.set()
            while firing.real_time_left > 0:
                past.wait(0.005)
            seen.append(firing.abandoned)
            past.set()
            return x

        net = construct([
            Place("In", int, [1]), Place("Out", int),
            Transition("Work", overrun, real_time_limit=0.05, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("y", "Out")]),
        ], clock=Clock.real(source))
        firing = await NetOperations.fire(net, "Work")
        assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
        source.move_on(datetime.timedelta(seconds=0.06))
        await asyncio.to_thread(past.wait, 5)
        assert seen == [True], "read from the clock, on time"
        assert firing is not None and firing.outcome is None, "noticed only at a call"
        await NetOperations.catch_up(net)
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "timed_out"
        assert isinstance(outcome.error, TransitionFailedError) and isinstance(outcome.error.__cause__, TimedOutError)

    @pytest.mark.asyncio
    async def test_a_cancelled_wait_leaves_the_firing_in_flight_and_a_later_call_lands_it(self):
        """A firing ``fire`` launched is the net's: waiting is only waiting."""
        gate = Gate()
        net = lane(gate.function)
        waiting = asyncio.ensure_future(NetOperations.fire(net, "Work", wait=True))
        await asyncio.to_thread(gate.started.wait, 5)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert FiringCounts.in_flight(net, "Work") == 1
        gate.open.set()
        await asyncio.to_thread(gate.returned.wait, 5)
        [landed] = await NetOperations.catch_up(net)
        assert landed.outcome is not None and landed.outcome.landed and net.place("Out").tokens == [10]

    @pytest.mark.asyncio
    async def test_a_wait_is_for_the_firings_of_the_net_it_is_given(self):
        gate = Gate()
        net, other = lane(gate.function), lane(double)
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        with pytest.raises(ValueError, match="another net"):
            await NetOperations.wait(other, [firing])
        gate.open.set()
        await NetOperations.wait(net, [firing])


# --- B. a run takes over what is in flight --------------------------------------------------------


class TestARun:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    async def test_a_run_takes_over_what_is_in_flight_and_lands_it(self, mode):
        """Rule 13."""
        gate = Gate()
        net = lane(gate.function, tokens=(1, 2))
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
        await asyncio.to_thread(gate.started.wait, 5)
        gate.open.set()
        summary = await asyncio.wait_for(run, 5)
        assert firing.outcome is not None and firing.outcome.landed
        assert net.place("Out").tokens == [10, 20]
        assert summary.counts == Counts(reserved=1, launched=1, landed=2), (
            "the run counts its own launch, and the landing of the firing it took over as well (since part two)"
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    async def test_a_failure_among_the_firings_it_took_over_ends_the_run(self, mode):
        """Part two, rule 23: a firing in flight as the run starts that fails counts as
        failed in its summary, not as launched by it, and ends the run as any failure
        does."""
        started, release = threading.Event(), threading.Event()

        def breaks(x: int) -> int:
            started.set()
            assert release.wait(5)
            raise ValueError(f"cannot take {x}")

        net = lane(breaks, tokens=(1, 2))
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        context = RunContext(net=net, mode=mode)
        run = asyncio.ensure_future(Runner.run(context))
        await asyncio.to_thread(started.wait, 5)
        release.set()
        with pytest.raises(TransitionFailedError):
            await asyncio.wait_for(run, 5)
        assert firing.outcome is not None and firing.outcome.kind == "transition_function"
        # The run's tally, which its summary reports: not launched by it, failed in it.
        assert (context.n_launched, context._n_landed, context._n_failed) == (0, 0, 1)


# --- C. the thread limit -------------------------------------------------------------------------


class TestTheThreadLimit:

    @pytest.mark.asyncio
    async def test_a_step_launches_what_fits_and_a_named_fire_that_does_not_is_refused(self):
        """Rules 15 and 16: what is in use is the net's, whoever launched it."""
        gate = Gate()
        net = lane(gate.function, tokens=(1, 2, 3), auto_concurrency=3)
        firings = await NetOperations.step(net, threads=2)
        assert len(firings) == 2, "two fit a limit of two"
        with pytest.raises(WaitingForThreadError) as refused:
            await NetOperations.fire(net, "Work", threads=2)
        assert (refused.value.transition, refused.value.limit, refused.value.in_use) == ("Work", 2, 2)
        assert (refused.value.in_flight, refused.value.refused) == ({1: 2}, False)
        assert str(refused.value) == (
            "firing 'Work' by name is refused: transition 'Work' waits for a thread, since 2 of the thread limit of 2 "
            "is in use, by functions running on threads: 2 on a thread of its own; it may launch once the threads in "
            "use leave room for it"
        )
        thread_limit = ThreadLimits.of_net(net)
        assert (thread_limit.limit, thread_limit.in_flight, thread_limit.refused) == (
            2, {1: 2}, False,
        ), "the limit in force"
        assert ThreadLimits.waiting(net, thread_limit) == ["Work"]
        gate.open.set()
        await NetOperations.wait(net, firings)
        assert ThreadLimits.of_net(net).in_flight == {}

    @pytest.mark.asyncio
    async def test_a_wait_for_a_thread_says_which_functions_use_the_threads_in_use(self):
        """Rule 16: ``Own`` on a thread of its own and two ``Shared`` at 4 to a thread use
        3/2 of a limit of 2, so ``Big``, on a thread of its own, waits; the words say
        what uses the threads, by share, fewest to a thread first."""
        own, shared = Gate(), Gate()
        net = construct([
            Place("A", int, [1]), Place("B", int, [1, 2]), Place("C", int, [1]), Place("Out", int),
            Transition("Shared", shared.function, per_thread=4, auto_concurrency=2,
                       inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
            Transition("Own", own.function, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")]),
            Transition("Big", double, inputs=[Arcs.take("x", "C")], outputs=[Arcs.output("y", "Out")]),
        ])
        firings = [
            await NetOperations.fire(net, "Shared", threads=2), await NetOperations.fire(net, "Shared", threads=2),
            await NetOperations.fire(net, "Own", threads=2),
        ]
        try:
            with pytest.raises(WaitingForThreadError) as refused:
                await NetOperations.fire(net, "Big", threads=2)
            assert (refused.value.in_use, refused.value.in_flight, refused.value.refused) == (
                Fraction(3, 2), {1: 1, 4: 2}, False,
            )
            assert str(refused.value) == (
                "firing 'Big' by name is refused: transition 'Big' waits for a thread, since 3/2 of the thread limit "
                "of 2 is in use, by functions running on threads: 1 on a thread of its own, 2 at 4 to a thread; it "
                "may launch once the threads in use leave room for it"
            )
        finally:
            own.open.set()
            shared.open.set()
        await NetOperations.wait(net, [firing for firing in firings if firing is not None])

    @pytest.mark.asyncio
    async def test_a_fire_naming_none_passes_over_a_transition_that_does_not_fit_which_holds_lower_ones_back(self):
        """Rule 16: firable, holding lower priority back, not offered."""
        gate = Gate()
        net = construct([
            Place("In", int, [1, 2]), Place("Cheap", int, [3]), Place("Out", int),
            Transition("Work", gate.function, priority=1, auto_concurrency=2,
                       inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
            Transition("Note", double, inline=True, inputs=[Arcs.take("x", "Cheap")], outputs=[Arcs.output("y", "Out")]),
        ])
        first = await NetOperations.fire(net, threads=1)
        assert first is not None and first.transition == "Work"
        assert await NetOperations.fire(net, threads=1) is None, "Work waits for a thread; Note is held back"
        assert TransitionStatuses.of_net(net)["Work"].firable and not TransitionStatuses.of_net(net)["Note"].firable
        with pytest.raises(OutrankedError):
            await NetOperations.fire(net, "Note", threads=1)
        gate.open.set()
        await NetOperations.wait(net, [first])

    @pytest.mark.asyncio
    async def test_the_calls_in_the_nets_inside_count(self):
        """Rule 15."""
        gate = Gate()
        inner = lane(gate.function)
        outer = construct([
            SubnetPlace("Room", inner), Place("Jobs", int, [5]), Place("Done", int),
            Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        ])
        inside = await NetOperations.fire(inner, "Work")
        with pytest.raises(WaitingForThreadError):
            await NetOperations.fire(outer, "Own", threads=1)
        assert ThreadLimits.of_net(outer, 1).in_flight == {1: 1}
        gate.open.set()
        assert inside is not None
        await NetOperations.wait(inner, [inside])
        own = await NetOperations.fire(outer, "Own", threads=1, wait=True)
        assert own is not None and outer.place("Done").tokens == [10]

    @pytest.mark.asyncio
    async def test_a_thread_refused_with_a_transition_function_in_flight_is_a_wait_and_a_step_keeps_what_it_launched(
        self, monkeypatch,
    ):
        """Rule 17: below the limit, the system refuses a thread; with a transition
        function of the net in flight on one it is a wait, as at the limit, and a step
        hands back what it had launched."""
        gate = Gate()
        net = lane(gate.function, tokens=(1, 2), auto_concurrency=2)
        start = threading.Thread.start
        started: list = []

        def once(thread):
            started.append(thread)
            if len(started) > 1:
                raise RuntimeError("can't start new thread")
            start(thread)

        monkeypatch.setattr(threading.Thread, "start", once)
        firings = await NetOperations.step(net, threads=8)
        assert len(firings) == 1, "the second was refused a thread, a wait"
        assert ThreadLimits.of_net(net).refused
        with pytest.raises(WaitingForThreadError, match="the system refused a thread"):
            await NetOperations.fire(net, "Work", threads=8)
        monkeypatch.undo()
        gate.open.set()
        await NetOperations.wait(net, firings)
        assert not ThreadLimits.of_net(net).refused, "asked again once a firing landed"

    @pytest.mark.asyncio
    async def test_a_thread_refused_in_a_tree_holds_the_tree_back_until_a_try_on_a_thread_anywhere_in_it_ends(
        self, monkeypatch,
    ):
        """Rule 15: the system refuses ``Own`` a thread while ``Work``, in the subnet,
        counts, and every net of the tree reads the refusal. Once a call lands ``Work``
        in the subnet, the refusal is lifted in the whole tree: ``Own`` launches, though
        the net around landed nothing of its own. A refusal met in the subnet, while
        ``Own`` counts, is lifted likewise by ``Own``'s landing."""

        def tree(own, work) -> tuple[Net, Net]:
            inner = lane(work)
            outer = construct([
                SubnetPlace("Room", inner), Place("Jobs", int, [5]), Place("Done", int),
                Transition("Own", own, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
            ])
            return outer, inner

        def refused(thread):
            raise RuntimeError("can't start new thread")

        def readings(outer: Net, inner: Net) -> tuple[bool, bool]:
            return ThreadLimits.of_net(outer).refused, ThreadLimits.of_net(inner).refused

        gate = Gate()
        outer, inner = tree(double, gate.function)
        work = await NetOperations.fire(inner, "Work", threads=8)
        assert work is not None
        monkeypatch.setattr(threading.Thread, "start", refused)
        with pytest.raises(WaitingForThreadError) as waits:
            await NetOperations.fire(outer, "Own", threads=8)
        monkeypatch.undo()
        assert str(waits.value) == (
            "firing 'Own' by name is refused: transition 'Own' waits for a thread, since the system refused a thread "
            "while a transition function in the net's tree runs on one, and 1 of the thread limit of 8 is in use, by "
            "functions running on threads: 1 on a thread of its own; it may launch once the tree next records how a "
            "try on a thread ended"
        )
        assert (waits.value.in_use, waits.value.in_flight, waits.value.refused) == (1, {1: 1}, True)
        assert readings(outer, inner) == (True, True)
        gate.open.set()
        await NetOperations.wait(inner, [work])
        assert readings(outer, inner) == (False, False)
        own = await NetOperations.fire(outer, "Own", threads=8, wait=True)
        assert own is not None and own.outcome is not None and own.outcome.landed

        gate = Gate()
        outer, inner = tree(gate.function, double)
        own = await NetOperations.fire(outer, "Own", threads=8)
        assert own is not None
        monkeypatch.setattr(threading.Thread, "start", refused)
        with pytest.raises(WaitingForThreadError, match="the system refused a thread"):
            await NetOperations.fire(inner, "Work", threads=8)
        monkeypatch.undo()
        assert readings(outer, inner) == (True, True)
        gate.open.set()
        await NetOperations.wait(outer, [own])
        assert readings(outer, inner) == (False, False)
        work = await NetOperations.fire(inner, "Work", threads=8, wait=True)
        assert work is not None and work.outcome is not None and work.outcome.landed

    @pytest.mark.asyncio
    async def test_a_thread_refused_is_asked_for_again_as_an_abandoned_firing_fails_before_its_share_comes_back(
        self, monkeypatch,
    ):
        """Rule 15: the system refuses ``Own`` a thread while ``Work`` counts. Cancelled,
        ``Work`` fails and its function, still running, is abandoned: the net has
        recorded how its try ended, so the refusal is lifted then, though its share
        counts on until its return is told. The refusal says so, and a fire of ``Own``
        is no longer refused for want of a thread, but for the abandoned function, as
        every launch in its tree is until it returns."""
        gate = Gate()
        net = construct([
            Place("Jobs", int, [1]), Place("Others", int, [2]), Place("Done", int),
            Transition("Work", gate.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
            Transition("Own", double, inputs=[Arcs.take("x", "Others")], outputs=[Arcs.output("y", "Done")]),
        ])

        def refused(thread):
            raise RuntimeError("can't start new thread")

        work = await NetOperations.fire(net, "Work", threads=8)
        assert work is not None and await asyncio.to_thread(gate.started.wait, 5)
        monkeypatch.setattr(threading.Thread, "start", refused)
        with pytest.raises(WaitingForThreadError) as waits:
            await NetOperations.fire(net, "Own", threads=8)
        monkeypatch.undo()
        assert str(waits.value).endswith("; it may launch once the tree next records how a try on a thread ended")
        assert ThreadLimits.of_net(net).refused
        try:
            assert await NetOperations.cancel_in_flight(net) == [work]
            assert work.outcome is not None and work.outcome.kind == "cancelled"
            limit = ThreadLimits.of_net(net)
            assert not limit.refused, "lifted as the net recorded how Work's try ended"
            assert ThreadLimits.in_use(limit) == 1, "Work's share counts on until its return is told"
            with pytest.raises(FunctionStillRunningError):
                await NetOperations.fire(net, "Own", threads=8)
        finally:
            gate.open.set()
        assert await asyncio.to_thread(gate.returned.wait, 5)
        await NetOperations.catch_up(net)
        assert ThreadLimits.in_use(ThreadLimits.of_net(net)) == 0, "its share given back as its return is told"
        own = await NetOperations.fire(net, "Own", threads=8, wait=True)
        assert own is not None and own.outcome is not None and own.outcome.landed

    @pytest.mark.asyncio
    async def test_a_step_that_launched_something_keeps_it_when_no_thread_can_be_had(self, monkeypatch):
        """Rule 17: with no transition function on a thread in flight it is
        ``thread_unavailable``, raised by a step that launched nothing; one that launched
        something hands it back."""
        net = construct([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("Quick", double, inline=True, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")]),
            Transition("Slow", double, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ])

        def refuse(thread):
            raise RuntimeError("can't start new thread")

        monkeypatch.setattr(threading.Thread, "start", refuse)
        [quick] = await NetOperations.step(net)
        assert quick.transition == "Quick" and net.place("B").tokens == [2]
        with pytest.raises(ThreadUnavailableError):
            await NetOperations.step(net)

    @pytest.mark.asyncio
    async def test_a_choice_refused_a_thread_puts_the_round_robin_cursor_back(self, monkeypatch):
        """Rule 18: so the refused choice is the next one offered."""
        gate = Gate()
        net = construct([
            Place("Hold", int, [0]), Place("In", int, [1, 2]), Place("Out", int),
            Transition("Busy", gate.function, inputs=[Arcs.take("x", "Hold")], outputs=[Arcs.output("y", "Out")]),
            Transition("A", double, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
            Transition("B", double, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        ], tie_break="round_robin", transition_selector=None)
        busy = await NetOperations.fire(net, "Busy")
        cursor = net._last_pick
        monkeypatch.setattr(threading.Thread, "start", lambda thread: (_ for _ in ()).throw(RuntimeError("no")))
        assert await NetOperations.fire(net) is None, "every choice needs a thread"
        assert net._last_pick == cursor, "the cursor put back"
        monkeypatch.undo()
        gate.open.set()
        assert busy is not None
        await NetOperations.wait(net, [busy])
        chosen = await NetOperations.fire(net, wait=True)
        assert chosen is not None and chosen.transition == "A", "the refused choice is the next one offered"


# --- D. refusals ----------------------------------------------------------------------------------


class TestRefusals:

    @pytest.mark.asyncio
    async def test_a_transition_that_does_not_exist(self):
        net = lane(double)
        with pytest.raises(UnknownTransitionError) as refused:
            await NetOperations.fire(net, "Nowhere")
        assert refused.value.transition == "Nowhere"

    @pytest.mark.asyncio
    async def test_not_enabled_says_why_and_comes_before_outranked(self):
        """Rule 20: switched off; its auto-concurrency reached; no binding."""
        gate = Gate()
        net = construct([
            Place("In", int, [1, 2]), Place("Low", int, [3]), Place("Out", int),
            Transition("Work", gate.function, priority=1, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
            Transition("Lesser", double, inputs=[Arcs.take("x", "Low")], outputs=[Arcs.output("y", "Out")]),
            Transition("Empty", double, inputs=[Arcs.take("x", "Out")], outputs=[Arcs.output("y", "Low")]),
        ], exposed=True)
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(SwitchOff("Lesser"))
        Runner.drain_inbox(ctx)
        with pytest.raises(NotEnabledError, match="switched off"):
            await NetOperations.fire(net, "Lesser")
        with pytest.raises(NotEnabledError, match="no binding"):
            await NetOperations.fire(net, "Empty")
        firing = await NetOperations.fire(net, "Work")
        with pytest.raises(NotEnabledError, match="its auto-concurrency, 1, is reached") as refused:
            await NetOperations.fire(net, "Work")
        assert refused.value.why == "its auto-concurrency, 1, is reached"
        gate.open.set()
        assert firing is not None
        await NetOperations.wait(net, [firing])

    @pytest.mark.asyncio
    async def test_outranked_comes_before_waiting_for_a_free_token(self):
        """Rule 20: ``Take`` fits only the token ``Look`` reads, and ``Top``, put in after
        ``Look`` launched, outranks it: outranked first; then, ``Top`` gone, waiting for
        the token, ``TokensBeingReadError`` naming the firing that reads it."""
        gate = Gate()

        def look(box: int, _g: int) -> int:
            return gate.function(box)

        net = construct([
            Place("Box", int, [7]), Place("G", int, [0]), Place("Top", int), Place("Out", int),
            Transition("Look", look, inputs=[Arcs.read("box", "Box"), Arcs.take("_g", "G")],
                       outputs=[Arcs.output("y", "Out")]),
            Transition("Take", double, inputs=[Arcs.take("x", "Box")], outputs=[Arcs.output("y", "Out")]),
            Transition("Top", double, inline=True, priority=1, inputs=[Arcs.take("x", "Top")],
                       outputs=[Arcs.output("y", "Out")]),
        ], exposed=True)
        looking = await NetOperations.fire(net, "Look")
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Extend("Top", [1]))
        Runner.drain_inbox(ctx)
        with pytest.raises(OutrankedError):
            await NetOperations.fire(net, "Take")
        await NetOperations.fire(net, "Top")
        with pytest.raises(TokensBeingReadError) as refused:
            await NetOperations.fire(net, "Take")
        assert (refused.value.transition, refused.value.holder, refused.value.firing) == ("Take", "Look", 1)
        gate.open.set()
        assert looking is not None
        await NetOperations.wait(net, [looking])
        taken = await NetOperations.fire(net, "Take", wait=True)
        assert taken is not None and taken.outcome is not None and taken.outcome.landed

    @pytest.mark.asyncio
    async def test_a_carrier_whose_net_has_a_firing_in_flight(self):
        gate = Gate()
        inner = lane(gate.function)
        outer = construct([
            Place("Boxes", Net, [inner], nested=True, stepping="passive"), Place("Taken", Net, nested=True),
            Transition("Grab", lambda box: box, inputs=[Arcs.take("box", "Boxes")], outputs=[Arcs.output("y", "Taken")]),
        ], exposed=True)
        inside = await NetOperations.fire(inner, "Work")
        with pytest.raises(CarrierBusyError) as refused:
            await NetOperations.fire(outer, "Grab")
        assert (refused.value.transition, refused.value.holder) == ("Grab", "Work")
        gate.open.set()
        assert inside is not None
        await NetOperations.wait(inner, [inside])

    @pytest.mark.asyncio
    async def test_a_fire_naming_none_and_a_step_are_not_refused_for_what_stops_one_transition(self):
        """Rule 20: outranked, waiting for a token or a thread, they launch nothing."""
        gate = Gate()
        net = lane(gate.function)
        firing = await NetOperations.fire(net, "Work")
        assert await NetOperations.fire(net) is None and await NetOperations.step(net) == []
        gate.open.set()
        assert firing is not None
        await NetOperations.wait(net, [firing])

    @pytest.mark.asyncio
    async def test_a_press_that_fires_launches_or_is_refused_with_the_reason(self):
        """Rule 22: a press of a fire control is a fire, returning at launch."""
        gate = Gate()
        net = lane(gate.function)
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        apply_control(ctx, ControlSpec.fire("Work", "Work"), None)
        assert Runner.drain_inbox(ctx) == 1 and FiringCounts.in_flight(net, "Work") == 1
        apply_control(ctx, ControlSpec.fire("Work", "Work"), None)
        with pytest.raises(NotEnabledError):
            Runner.drain_inbox(ctx)
        gate.open.set()
        await turns_until(gate.returned.is_set)
        [landed] = await NetOperations.catch_up(net)
        assert landed.outcome is not None and landed.outcome.landed


# --- E. the hold ----------------------------------------------------------------------------------


class TestTheHold:

    @staticmethod
    def nets(gate: Gate) -> tuple[Net, Net]:
        clerk = construct([
            Place("Inbox", int, [1, 2], port=True), Place("Ledger", int),
            Transition("File", gate.function, inputs=[Arcs.take("x", "Inbox")], outputs=[Arcs.output("y", "Ledger")]),
        ], exposed=True)
        outer = construct([
            Place("Posts", Net, [clerk], nested=True, stepping="passive"),
            Place("Grabbed", Net, nested=True, stepping="passive"), Place("Notes", int, [7]), Place("Read", int),
            Transition("Grab", lambda post: post, inputs=[Arcs.take("post", "Posts")],
                       outputs=[Arcs.output("y", "Grabbed")]),
            Transition("Note", double, inline=True, inputs=[Arcs.take("x", "Notes")], outputs=[Arcs.output("y", "Read")]),
        ], exposed=True)
        return outer, clerk

    @pytest.mark.asyncio
    async def test_a_hold_is_set_at_a_choice_and_lasts_until_its_transition_is_offered(self):
        """Rules 23 and 24: set by a step of the net around, kept through a firing by
        name there, and after the clerk's firing has landed, until a choice of the net
        around offers ``Grab``. Meanwhile the clerk is refused a fire, named or not, a
        step and a run, naming ``Grab`` and the net around."""
        gate = Gate()
        outer, clerk = self.nets(gate)
        filing = await NetOperations.fire(clerk, "File")
        assert filing is not None and Firable.holder(clerk) is None
        stepped = await NetOperations.step(outer)
        assert [firing.transition for firing in stepped] == ["Note"], "Grab waits for the busy clerk's token"
        assert Firable.holder(clerk) is not None, "set at the choice"
        ctx = RunContext(net=outer, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Extend("Notes", [8]))
        Runner.drain_inbox(ctx)
        await NetOperations.fire(outer, "Note", wait=True)
        assert Firable.holder(clerk) is not None, "a firing by name around does not end it"
        gate.open.set()
        await NetOperations.wait(clerk, [filing])
        for launch in (
            NetOperations.fire(clerk), NetOperations.fire(clerk, "File"), NetOperations.step(clerk),
            Runner.run(RunContext(net=clerk)),
        ):
            with pytest.raises(NetHeldError) as held:
                await launch
            assert held.value.transition == "Grab" and held.value.around == f"#{outer.net_id}"
        assert clerk.place("Inbox").tokens == [2], "its firing landed; it launched nothing new"
        grabbed = await NetOperations.fire(outer, wait=True)
        assert grabbed is not None and grabbed.transition == "Grab" and Firable.holder(clerk) is None


# --- F. observation ---------------------------------------------------------------------------------


class TestObservation:

    def test_an_inner_net_keeps_its_own_record_switch(self):
        """Rule 30: the switch of a net around neither turns it on nor off, and the net
        around records the events of the nets inside it while its own is on."""
        inner = lane(double, inline=True, record_events=True)
        outer = construct([SubnetPlace("Room", inner)], record_events=False)
        asyncio.run(NetOperations.fire(outer, wait=True))
        assert inner.record_events is True, "not overwritten by the net around"
        assert [type(event) for event in inner.drain_events()] == [Launched, Landed], "its own record kept"
        assert outer.drain_events() == []
        quiet = lane(double, inline=True)
        recording = construct([SubnetPlace("Room", quiet)], record_events=True)
        asyncio.run(NetOperations.fire(recording, wait=True))
        assert quiet.record_events is False and quiet.drain_events() == []
        assert [type(event.event) for event in recording.drain_events()] == [Launched, Landed]

    def test_a_net_that_arrives_inside_an_observed_net_is_told_as_it_is(self):
        """Rule 31: a net changed unseen since it was built is told one ``Added`` per
        token it holds, at every depth, after the event that announces its token; a net
        whose every change was told is not told again; one told before and changed
        unseen since says ``Resynced`` for each of its places. A net just built has
        nothing to tell (what its building did is no change)."""
        deepest = construct([Place("Deep", int, [9])], exposed=True)
        cabin = construct([Place("Seats", str), Place("Trunk", Net, [deepest], nested=True)], exposed=True)
        NestedNets.put(cabin, "Seats", ["Iris"])  # changed unseen
        outer = construct([Place("Depot", Net, nested=True, stepping="passive")], exposed=True)
        seen: list = []
        NetOperations.observe(outer, lambda event, path, _net: seen.append((event, path)))
        ctx = RunContext(net=outer, inbox=asyncio.Queue())

        def arrive(net: Net) -> list:
            seen.clear()
            ctx.inbox.put_nowait(Extend("Depot", [net]))
            Runner.drain_inbox(ctx)
            return list(seen)

        depot = outer.place("Depot")
        told = arrive(cabin)
        way = (PathStep("Depot", depot.token_ids[0], ""),)
        deeper = (*way, PathStep("Trunk", cabin.place("Trunk").token_ids[0], ""))
        assert told == [
            (Added("Depot", depot.token_ids[0]), ()),
            (Added("Seats", cabin.place("Seats").token_ids[0]), way),
            (Added("Trunk", cabin.place("Trunk").token_ids[0]), way),
            (Added("Deep", deepest.place("Deep").token_ids[0]), deeper),
        ]
        NestedNets.take(outer, "Depot")
        assert [type(event) for event, _path in arrive(cabin)] == [Added], "every change told: nothing again"
        NestedNets.take(outer, "Depot")
        NestedNets.put(cabin, "Seats", ["Bo"])  # changed unseen
        assert [(type(event), getattr(event, "place", None)) for event, _path in arrive(cabin)] == [
            (Added, "Depot"), (Resynced, "Seats"), (Resynced, "Trunk"),
        ]
        fresh = construct([Place("Seats", str, ["Cy"])], exposed=True)
        assert [type(event) for event, _path in arrive(fresh)] == [Added], "a net just built: nothing to tell"

    @pytest.mark.asyncio
    async def test_an_observer_that_stops_on_failure_ends_a_run_once_what_is_in_flight_has_landed(self):
        """Rule 29: ``Slow`` is in flight when ``Quick`` lands and the observer fails;
        the run lands ``Slow`` and ends with the observer's error."""
        gate = Gate()
        net = construct([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("Slow", gate.function, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")]),
            Transition("Quick", double, inline=True, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ])

        def fail_at_quick(event, _path, _net) -> None:
            if isinstance(event, Landed) and event.transition == "Quick":
                gate.open.set()
                raise KeyError("seen")

        NetOperations.observe(net, fail_at_quick, stop_on_failure=True)
        with pytest.raises(KeyError, match="seen"):
            await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
        assert sorted(net.place("Out").tokens) == [4, 10], "Slow landed before the run ended"
        assert FiringCounts.of_net(net) == Counts(reserved=2, launched=2, landed=2) and net.observer_failures == 1

    @pytest.mark.asyncio
    async def test_a_fire_hands_on_the_error_of_an_observer_that_stops_once_the_launch_is_whole(self):
        """Rule 29: the firing is in flight, its transition function running; a later call lands it."""
        net = lane(double)

        def fail_at_launch(event, _path, _net) -> None:
            if isinstance(event, Launched):
                raise KeyError("seen")

        NetOperations.observe(net, fail_at_launch, stop_on_failure=True)
        with pytest.raises(KeyError, match="seen"):
            await NetOperations.fire(net, "Work")
        assert FiringCounts.in_flight(net, "Work") == 1
        [landed] = await turns_and_catch_up(net)
        assert landed.outcome is not None and landed.outcome.landed and net.place("Out").tokens == [2]


async def turns_and_catch_up(net: Net) -> list[Firing]:
    """``catch_up`` until something has ended: a transition function on a thread runs beside the loop."""
    for _ in range(2000):
        ended = await NetOperations.catch_up(net)
        if ended:
            return ended
        await asyncio.sleep(0.001)
    raise AssertionError("nothing ended")
