"""Tests for Runner cancellation semantics.

Cancelling a concurrent run must not orphan in-flight transition functions: inputs
are consumed at launch and outputs are deposited by the loop. Both concurrent
loops cancel their in-flight tasks and clear ``net.in_flight`` on the way out. A
failed firing, and a stop, let the other transition functions in flight land first,
each by its own real-time limit at the latest.

A cancelled firing is a failed firing, in every way of running:
what it took is back where it was, ``Failed`` of kind ``"cancelled"`` is recorded
and counted, and the cancellation goes on to whoever cancelled. A function that does
not stop, on a thread or an async transition function that carries on, runs on,
abandoned: what it returns goes nowhere, a change it tries to a net is refused, and
``FunctionReturned`` is recorded by the next call on the net once it returns.
"""

import asyncio
import datetime
import threading

import pytest

from petritype import Clock, Counts, FiringCounts, ManualTime, NestedNets, PassOn, ReadOnlyError
from petritype.core.events import ArcToken, Failed, FunctionReturned, Launched
from petritype.core.net_components import (
    AbandonedFunctions,
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    TransitionFailedError,
)
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import until


LIMIT = datetime.timedelta(seconds=5)


def _real_time() -> ManualTime:
    """Real time the test moves by hand, so that no limit passes before it is moved."""
    return ManualTime(datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc))


def _slow_net(started: asyncio.Event, function_state: dict):
    """In -(Slow)-> Out where Slow blocks until cancelled, recording what happened."""

    async def slow(x: int) -> int:
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            function_state['cancelled'] = True
            raise
        return x

    return NetOperations.build([
        Place('In', int, [1]),
        Transition('Slow', slow, inputs=[Arcs.take('x', 'In')], outputs=[Arcs.output("out", 'Out')]),
        Place('Out', int),
    ], record_events=True)


async def _settle():
    """Give the event loop a few passes so requested cancellations are delivered."""
    for _ in range(5):
        await asyncio.sleep(0)


class TestConcurrentCancellation:
    @pytest.mark.asyncio
    async def test_run_to_completion_cancels_in_flight_tasks(self):
        started = asyncio.Event()
        function_state = {'cancelled': False}
        net = _slow_net(started, function_state)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        run = asyncio.ensure_future(Runner.run_to_completion(ctx))
        await started.wait()  # the transition function is mid-flight
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        await _settle()
        assert function_state['cancelled'] is True
        assert net.in_flight == set()
        # The token it took is back where it was, with its id, and the firing failed.
        assert net.place_named('In').tokens == [1]
        assert net.place_named('In').token_ids == (1,)
        assert net.place_named('Out').tokens == []
        assert FiringCounts.of_transition(net, 'Slow') == Counts(reserved=1, launched=1, landed=0, failed=1)
        [launched, failed] = net.drain_events()
        assert isinstance(launched, Launched) and launched.firing == 1
        assert isinstance(failed, Failed)
        assert (failed.firing, failed.transition, failed.kind) == (1, 'Slow', 'cancelled')
        assert failed.put_back == (ArcToken('x', 'In', 1),)
        assert failed.error.startswith('CancelledError')

    @pytest.mark.asyncio
    async def test_run_indefinitely_cancels_in_flight_tasks(self):
        started = asyncio.Event()
        function_state = {'cancelled': False}
        net = _slow_net(started, function_state)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx, pace=0.01))
        await started.wait()
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        await _settle()
        assert function_state['cancelled'] is True
        assert net.in_flight == set()
        assert net.place_named('In').tokens == [1]
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, failed=1)

    @pytest.mark.asyncio
    async def test_failed_firing_does_not_orphan_a_peer_still_running_at_its_limit(self):
        # When one lane's transition function raises, the other lane's transition function
        # may land, by its own real-time limit. Still running then, it fails as timed out,
        # cancelled, and named.
        started, source = asyncio.Event(), _real_time()
        function_state = {'cancelled': False}

        async def slow(x: int) -> int:
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                function_state['cancelled'] = True
                raise
            return x

        async def boom(x: int) -> int:
            await started.wait()  # be sure the slow lane is airborne first
            raise RuntimeError('boom')

        net = NetOperations.build([
            Place('A', int, [1]),
            Transition('Slow', slow, inputs=[Arcs.take('x', 'A')], outputs=[Arcs.output("a_out", 'A Out')]),
            Place('A Out', int),
            Place('B', int, [1]),
            Transition('Boom', boom, inputs=[Arcs.take('x', 'B')], outputs=[Arcs.output("b_out", 'B Out')]),
            Place('B Out', int),
        ], real_time_limit=LIMIT.total_seconds(), record_events=True, clock=Clock.real(source))
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        run = asyncio.ensure_future(Runner.run_to_completion(ctx))
        await until(lambda: FiringCounts.of_transition(net, 'Boom').failed == 1)
        assert not run.done(), "it lets Slow land, by its limit"
        source.move_on(LIMIT)
        with pytest.raises(TransitionFailedError) as raised:
            await asyncio.wait_for(run, 5)
        await _settle()
        assert function_state['cancelled'] is True
        assert net.in_flight == set()
        [note] = raised.value.__notes__
        assert 'Slow' in note and 'failed as it landed' in note
        assert net.place_named('A Out').tokens == []
        # Both firings failed and both tokens are back: the peer's as cancelled.
        assert net.place_named('A').tokens == [1] and net.place_named('B').tokens == [1]
        assert FiringCounts.of_transition(net, 'Slow') == Counts(reserved=1, launched=1, failed=1)
        assert FiringCounts.of_transition(net, 'Boom') == Counts(reserved=1, launched=1, failed=1)
        failures = {event.transition: event.kind for event in net.drain_events() if isinstance(event, Failed)}
        assert failures == {'Boom': 'transition_function', 'Slow': 'timed_out'}


def _two_slow_lanes(started: asyncio.Event, **settings) -> Net:
    """Two transitions, each taking from ``In`` and waiting until cancelled."""

    async def slow(x: int) -> int:
        if x == 2:
            started.set()
        await asyncio.sleep(60)
        return x

    return NetOperations.build([
        Place('In', int, [1, 2, 3]),
        Transition('First', slow, inputs=[Arcs.take('x', 'In')], outputs=[Arcs.output('out', 'Out')]),
        Transition('Second', slow, inputs=[Arcs.take('x', 'In')], outputs=[Arcs.output('out', 'Out')]),
        Place('Out', int),
    ], record_events=True, **settings)


class TestACancelledFiringIsAFailedFiring:

    @pytest.mark.asyncio
    async def test_one_at_a_time_its_tokens_go_back_and_the_cancellation_goes_on(self):
        started = asyncio.Event()
        net = _slow_net(started, {'cancelled': False})
        ctx = RunContext(net=net)
        run = asyncio.ensure_future(Runner.run(ctx))
        await started.wait()
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert net.place_named('In').tokens == [1] and net.place_named('In').token_ids == (1,)
        assert net.in_flight == set()
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, landed=0, failed=1)
        assert ctx.n_launched == 1
        events = net.drain_events()
        assert [type(event) for event in events] == [Launched, Failed]
        assert events[1].kind == 'cancelled' and events[1].put_back == (ArcToken('x', 'In', 1),)

    @pytest.mark.asyncio
    async def test_a_concurrent_run_cancelled_from_outside_ends_both_firings_in_flight(self):
        started = asyncio.Event()
        net = _two_slow_lanes(started)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await started.wait()
        assert FiringCounts.of_net(net) == Counts(reserved=2, launched=2)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert net.place_named('In').tokens == [1, 2, 3]
        assert net.place_named('In').token_ids == (1, 2, 3)
        assert net.in_flight == set()
        assert FiringCounts.by_transition(net) == {
            'First': Counts(reserved=1, launched=1, failed=1), 'Second': Counts(reserved=1, launched=1, failed=1),
        }
        events = net.drain_events()
        assert [(type(event).__name__, event.firing, event.transition) for event in events] == [
            ('Launched', 1, 'First'), ('Launched', 2, 'Second'), ('Failed', 1, 'First'), ('Failed', 2, 'Second'),
        ]
        assert [event.kind for event in events if isinstance(event, Failed)] == ['cancelled', 'cancelled']
        assert [event.put_back for event in events if isinstance(event, Failed)] == [
            (ArcToken('x', 'In', 1),), (ArcToken('x', 'In', 2),),
        ]

    @pytest.mark.asyncio
    async def test_a_stop_of_a_concurrent_run_waits_for_its_firings_in_flight_to_their_limit(self):
        """A stop is no cancellation: the firings in flight land or
        reach their own limits, and the first that failed is raised."""
        started, source = asyncio.Event(), _real_time()
        net = _two_slow_lanes(started, real_time_limit=LIMIT.total_seconds(), clock=Clock.real(source))
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx, pace=0.01))
        await started.wait()
        ctx.stop.set()
        await _settle()
        assert not run.done(), "a stop waits for the firings in flight"
        source.move_on(LIMIT)
        with pytest.raises(TransitionFailedError) as raised:
            await asyncio.wait_for(run, 5)
        assert raised.value.transition_name == 'First' and 'Second' in raised.value.__notes__[0]
        assert net.place_named('In').tokens == [1, 2, 3]
        assert FiringCounts.of_net(net) == Counts(reserved=2, launched=2, failed=2)
        assert FiringCounts.of_net(net).unended == 0
        assert [event.kind for event in net.drain_events() if isinstance(event, Failed)] == ['timed_out'] * 2

    @pytest.mark.asyncio
    async def test_a_transition_function_that_would_not_stop_is_let_go_of_with_its_tokens_back_and_its_writes_refused(self):
        released = asyncio.Event()
        refused: list = []

        async def stubborn(box: Net) -> PassOn:
            while not released.is_set():
                try:
                    await released.wait()
                except asyncio.CancelledError:
                    continue  # carries on, against the rules
            try:
                NestedNets.put(box, 'Port', [1])
            except Exception as error:
                refused.append(error)
            return PassOn(box)

        box = NetOperations.build([Place('Port', int, port=True)])
        net = NetOperations.build([
            Place('Boxes', Net, [box], nested=True),
            Transition('Stubborn', stubborn, inputs=[Arcs.take('box', 'Boxes', reaches=['Port'])],
                       outputs=[Arcs.output('box', 'Done', passes_on='box')]),
            Place('Done', Net, nested=True),
        ], record_events=True, exposed=True)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await asyncio.sleep(0.01)
        run.cancel()
        with pytest.raises(asyncio.CancelledError) as raised:
            await run
        assert raised.value.__notes__[0].startswith(
            "petritype: had not returned as the run ended, so abandoned: Stubborn. What they took is back"
        )
        assert net.place_named('Boxes').tokens == [box]
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, failed=1)
        assert [(found.transition, found.firing) for found in AbandonedFunctions.of(net)] == [('Stubborn', 1)]
        released.set()
        for _ in range(20):
            await asyncio.sleep(0)
        assert len(AbandonedFunctions.of(net)) == 1, "returned, and told by no call yet"
        await NetOperations.catch_up(net)
        assert len(refused) == 1 and isinstance(refused[0], ReadOnlyError)
        assert box.place_named('Port').tokens == []
        assert net.place_named('Done').tokens == []
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, failed=1)
        assert AbandonedFunctions.of(net) == ()
        assert [event for event in net.drain_events() if isinstance(event, FunctionReturned)] == [
            FunctionReturned(firing=1, transition='Stubborn'),
        ]

    @pytest.mark.asyncio
    async def test_a_cancelled_firing_inside_a_net_within_is_that_nets_failure_and_moves_the_ring(self):
        started = asyncio.Event()
        inner = _slow_net(started, {'cancelled': False})
        outer = NetOperations.build([Place('Ring', Net, [inner], nested=True, stepping='take_turns')])
        run = asyncio.ensure_future(Runner.run(RunContext(net=outer)))
        await started.wait()
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert inner.place_named('In').tokens == [1]
        assert FiringCounts.of_net(inner) == Counts(reserved=1, launched=1, failed=1)
        assert FiringCounts.of_net(outer) == Counts()
        # A failed firing moves the ring's cursor to its member, a cancelled one too.
        assert outer._ring_cursor == inner.net_id


def _thread_net(release: threading.Event, calls: list) -> Net:
    """``In -(Slow)-> Out`` whose transition function runs on a thread: the first
    call waits for ``release``, then tries to write into the net its token carries
    and raises."""
    box = NetOperations.build([Place('Port', int, port=True)])

    def slow(box: Net) -> PassOn:
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            release.wait(10)
            try:
                NestedNets.put(box, 'Port', [1])
            except Exception as error:
                calls.append(error)
            raise RuntimeError('late')
        return PassOn(box)

    return NetOperations.build([
        Place('In', Net, [box], nested=True),
        Transition('Slow', slow, inputs=[Arcs.take('box', 'In', reaches=['Port'])],
                   outputs=[Arcs.output('box', 'Out', passes_on='box')]),
        Place('Out', Net, nested=True),
    ], record_events=True, exposed=True)


class TestATransitionFunctionOnAThreadThatOutlivesItsRun:

    @pytest.mark.parametrize('mode', [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_its_firing_fails_as_cancelled_and_what_it_does_later_lands_nowhere(self, mode):
        release, calls = threading.Event(), []
        net = _thread_net(release, calls)
        [box] = net.place_named('In').tokens

        async def cancelled_run():
            run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
            while not calls:
                await asyncio.sleep(0.001)
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
            assert net.place_named('In').tokens == [box]
            assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, failed=1)
            [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
            assert failed.kind == 'cancelled' and failed.put_back == (ArcToken('box', 'In', 1),)
            # The transition function runs on after the run has ended, and finishes now.
            release.set()
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)  # the next call on the net tells its return

        asyncio.run(cancelled_run())
        # Its write was refused and nothing landed; its error, raised out of no call, is told with its return.
        assert isinstance(calls[1], ReadOnlyError)
        assert box.place_named('Port').tokens == []
        assert net.place_named('Out').tokens == []
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, failed=1)
        assert [event for event in net.drain_events() if not isinstance(event, (Launched, Failed))] == [
            FunctionReturned(firing=1, transition='Slow', error='RuntimeError: late'),
        ]
        # A later run fires the token again, once, and lands it.
        summary = asyncio.run(Runner.run(RunContext(net=net, mode=mode)))
        assert summary.quiesced
        assert summary.counts == Counts(reserved=1, launched=1, landed=1)
        assert net.place_named('Out').tokens == [box] and net.place_named('In').tokens == []
        assert FiringCounts.of_net(net) == Counts(reserved=2, launched=2, landed=1, failed=1)
