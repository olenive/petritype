"""Tests for observing firings across execution modes.

An observer of a net (``NetOperations.observe``) is called at every change. Comparing two snapshots of
``FiringCounts.by_transition`` answers "what fired since I last looked" identically
under SEQUENTIAL and CONCURRENT. ``net.last_landed`` names only the latest landing.
"""

from unittest.mock import ANY
import asyncio
import threading

import pytest
from pydantic import BaseModel

from petritype.core.events import ArcToken, Landed, Launched, LaunchedToken
from petritype.core.events import PathStep
from petritype.core.net_components import (
    Arcs,
    Counts,
    FiringCounts,
    NestedNets,
    Net,
    NetOperations,
    Transition,
    Place,
    TransitionFailedError,
)
from petritype.runtime import ExecutionMode, Fire, RunContext, Runner
from firing_helpers import run_one


def increment(x: int) -> int:
    return x + 1


def _chain_net(length: int, tokens=(0,), inline=False):
    """A linear chain P0 -(T1)-> P1 -(T2)-> ... -(Tn)-> Pn with tokens in P0, the
    transition functions on threads unless ``inline``."""
    parts = [Place('P0', int, list(tokens))]
    for i in range(1, length + 1):
        parts += [
            Transition(
                f'T{i}', increment, inline=inline,
                inputs=[Arcs.take('x', f'P{i - 1}')],
                outputs=[Arcs.output(f"p{i}", f'P{i}')],
            ),
            Place(f'P{i}', int),
        ]
    return NetOperations.build(parts)


def _two_lane_net():
    """Two independent lanes, both enabled from the start. The concurrent sweep
    launches both in one pass and their (synchronous) transition functions
    complete in the same ``asyncio.wait`` batch — the case where
    ``last_landed`` alone would lose a firing."""
    return NetOperations.build([
        Place('A', int, [1]),
        Transition('Left', increment, inputs=[Arcs.take('x', 'A')], outputs=[Arcs.output("a_out", 'A Out')]),
        Place('A Out', int),
        Place('B', int, [1]),
        Transition('Right', increment, inputs=[Arcs.take('x', 'B')], outputs=[Arcs.output("b_out", 'B Out')]),
        Place('B Out', int),
    ])


def _accumulating_observer():
    """An observer that compares snapshots of ``FiringCounts.by_transition``
    between its calls, one an event.

    Returns ``(observe, state)`` where ``state['totals']`` accumulates the
    launches, landings and failures of every firing, by transition, and
    ``state['last_landed_at_deposit']`` records what ``last_landed`` showed at
    each call where some firing had landed since the one before.
    """
    state = {'previous': {}, 'totals': {}, 'last_landed_at_deposit': []}

    def observe(_event, _path, net):
        current = FiringCounts.by_transition(net)
        landed = False
        for name, now in current.items():
            before = state['previous'].get(name, Counts())
            if now == before:
                continue
            total = state['totals'].get(name, Counts())
            state['totals'][name] = Counts(
                reserved=total.reserved + now.reserved - before.reserved,
                launched=total.launched + now.launched - before.launched,
                landed=total.landed + now.landed - before.landed,
                failed=total.failed + now.failed - before.failed,
            )
            landed = landed or now.landed != before.landed
        state['previous'] = current
        if landed:
            state['last_landed_at_deposit'].append(net.last_landed)

    return observe, state


def _three_lane_net(exposed=False):
    """Three independent lanes, ``A``, ``B`` and ``C``, each moving its tokens
    from ``<lane> In`` to ``<lane> Out`` one at a time; none holds a token."""
    parts = []
    for lane in ('A', 'B', 'C'):
        parts += [
            Place(f'{lane} In', int),
            Transition(
                lane, increment, inputs=[Arcs.take('x', f'{lane} In')], outputs=[Arcs.output('out', f'{lane} Out')],
            ),
            Place(f'{lane} Out', int),
        ]
    return NetOperations.build(parts, exposed=exposed)


class TestTheSummaryCountsTheCall:
    """``RunSummary.counts`` and ``transition_counts`` are what moved between the
    counts at the start of the call and at its end."""

    @pytest.mark.asyncio
    async def test_a_first_call_reports_every_count(self):
        net = _three_lane_net(exposed=True)
        NestedNets.put(net, 'A In', [1, 2])
        NestedNets.put(net, 'B In', [1])
        summary = await Runner.run(RunContext(net=net))
        assert summary.transition_counts == {'A': Counts(reserved=2, launched=2, landed=2), 'B': Counts(reserved=1, launched=1, landed=1)}
        assert summary.counts == Counts(reserved=3, launched=3, landed=3)

    @pytest.mark.asyncio
    async def test_a_transition_whose_counts_did_not_move_is_left_out(self):
        net = _three_lane_net(exposed=True)
        NestedNets.put(net, 'A In', [1, 2])
        NestedNets.put(net, 'B In', [1])
        await Runner.run(RunContext(net=net))
        NestedNets.put(net, 'B In', [1, 2])
        summary = await Runner.run(RunContext(net=net))
        assert summary.transition_counts == {'B': Counts(reserved=2, launched=2, landed=2)}
        assert summary.counts == Counts(reserved=2, launched=2, landed=2)
        assert FiringCounts.by_transition(net) == {
            'A': Counts(reserved=2, launched=2, landed=2), 'B': Counts(reserved=3, launched=3, landed=3), 'C': Counts(),
        }

    @pytest.mark.asyncio
    async def test_a_call_that_fires_nothing_reports_nothing(self):
        net = _three_lane_net(exposed=True)
        NestedNets.put(net, 'A In', [1, 2, 3, 4])
        await Runner.run(RunContext(net=net))
        summary = await Runner.run(RunContext(net=net))
        assert summary.transition_counts == {}
        assert summary.counts == Counts()

    @pytest.mark.asyncio
    async def test_several_firings_of_one_transition_are_summed(self):
        net = _three_lane_net(exposed=True)
        NestedNets.put(net, 'A In', [1])
        await Runner.run(RunContext(net=net))
        NestedNets.put(net, 'A In', [1, 2, 3])
        summary = await Runner.run(RunContext(net=net))
        assert summary.transition_counts == {'A': Counts(reserved=3, launched=3, landed=3)}
        assert FiringCounts.of_transition(net, 'A') == Counts(reserved=4, launched=4, landed=4)


class TestObserverSeesEveryFiring:
    @pytest.mark.asyncio
    async def test_concurrent_chain_reports_every_transition(self):
        net = _chain_net(12)
        observe, state = _accumulating_observer()
        NetOperations.observe(net, observe)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        await Runner.run_to_completion(ctx)
        assert state['totals'] == {f'T{i}': Counts(reserved=1, launched=1, landed=1) for i in range(1, 13)}

    @pytest.mark.asyncio
    async def test_last_landed_is_set_at_concurrent_deposits(self):
        # Regression: the concurrent loops used to never set it, so every deposit
        # an observer saw named None.
        net = _chain_net(12)
        observe, state = _accumulating_observer()
        NetOperations.observe(net, observe)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        await Runner.run_to_completion(ctx)
        assert state['last_landed_at_deposit']
        assert all(name is not None for name in state['last_landed_at_deposit'])

    @pytest.mark.asyncio
    @pytest.mark.parametrize('mode', [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    async def test_a_run_ends_with_last_landed_naming_its_last_landing(self, mode):
        # The attempt that finds nothing to fire, which ends a run, clears nothing.
        net = _chain_net(3)
        await Runner.run(RunContext(net=net, mode=mode))
        assert net.last_landed == 'T3'

    @pytest.mark.asyncio
    async def test_same_batch_completions_are_not_lost(self):
        net = _two_lane_net()
        observe, state = _accumulating_observer()
        NetOperations.observe(net, observe)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        await Runner.run_to_completion(ctx)
        assert state['totals'] == {'Left': Counts(reserved=1, launched=1, landed=1), 'Right': Counts(reserved=1, launched=1, landed=1)}

    @pytest.mark.asyncio
    async def test_sequential_and_concurrent_report_identical_multisets(self):
        totals_by_mode = {}
        for mode in (ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT):
            net = _chain_net(5, tokens=(0, 10))
            observe, state = _accumulating_observer()
            NetOperations.observe(net, observe)
            ctx = RunContext(net=net, mode=mode)
            await Runner.run_to_completion(ctx)
            totals_by_mode[mode] = state['totals']
        assert totals_by_mode[ExecutionMode.SEQUENTIAL] == {f'T{i}': Counts(reserved=2, launched=2, landed=2) for i in range(1, 6)}
        assert totals_by_mode[ExecutionMode.SEQUENTIAL] == totals_by_mode[ExecutionMode.CONCURRENT]


def _single_transition_net(function, inline=False):
    """One transition ``Work`` from ``In`` (holding one token) to ``Out``, its
    transition function on a thread unless ``inline``."""
    return NetOperations.build([
        Place('In', int, [1]),
        Transition(
            'Work', function, inline=inline,
            inputs=[Arcs.take('x', 'In')],
            outputs=[Arcs.output("out", 'Out')],
        ),
        Place('Out', int),
    ])


class TestSequentialInFlight:
    """Sequential firing names the running transition in ``net.in_flight`` for
    the length of its transition function, and leaves the set empty once the
    transition function returns or raises, so a heartbeat reading the net can
    say what is working."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
    async def test_transition_function_sees_itself_in_flight_and_step_clears_it(self, inline):
        seen = []
        holder = {}

        def function(x: int) -> int:
            seen.append(set(holder['net'].in_flight))
            return x

        net = _single_transition_net(function, inline)
        holder['net'] = net
        assert await run_one(RunContext(net=net)) == 1
        assert seen == [{'Work'}]
        assert net.in_flight == set()

    @pytest.mark.asyncio
    async def test_a_function_on_a_thread_is_visible_from_the_event_loop(self):
        """A slow transition function on a thread leaves the loop free, so a
        watcher task on it plays the heartbeat: it must read the running
        transition's name while the transition function runs."""
        started = threading.Event()
        release = threading.Event()
        holder = {}
        seen_inside = []

        def function(x: int) -> int:
            seen_inside.append(set(holder['net'].in_flight))
            started.set()
            release.wait(timeout=5)
            return x

        net = _single_transition_net(function)
        holder['net'] = net
        step = asyncio.ensure_future(run_one(RunContext(net=net)))
        await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
        observed_while_running = set(net.in_flight)
        release.set()
        assert await step == 1
        assert seen_inside == [{'Work'}]
        assert observed_while_running == {'Work'}
        assert net.in_flight == set()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
    async def test_raising_transition_function_clears_in_flight(self, inline):
        def function(x: int) -> int:
            raise ValueError('boom')

        net = _single_transition_net(function, inline)
        with pytest.raises(TransitionFailedError):
            await run_one(RunContext(net=net))
        assert net.in_flight == set()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
    async def test_each_write_assigns_a_fresh_set(self, inline):
        """Readers on another thread rely on the reference being replaced, never
        mutated: a set captured during the transition function keeps its contents
        afterwards."""
        holder = {}
        captured = []

        def function(x: int) -> int:
            captured.append(holder['net'].in_flight)
            return x

        net = _single_transition_net(function, inline)
        holder['net'] = net
        await Runner.run_to_completion(RunContext(net=net))
        assert captured[0] == {'Work'}
        assert net.in_flight == set()
        assert net.in_flight is not captured[0]


def _in_flight_recorder():
    """An observer that appends ``(the event's kind, set(net.in_flight))`` on each call,
    and keeps a snapshot of the net at each launch.

    Returns ``(observe, calls, launches)``.
    """
    calls, launches = [], []

    def observe(event, _path, net):
        calls.append((type(event).__name__, set(net.in_flight)))
        if isinstance(event, Launched):
            launches.append({
                'tokens': {place.name: list(place.tokens) for place in net.places},
                'counts': FiringCounts.of_net(net),
                'last_landed': net.last_landed,
                'transition_counts': FiringCounts.by_transition(net),
            })

    return observe, calls, launches


class _Box(BaseModel):
    """A token holding one inner net, ``counter``."""

    inner: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {'counter': self.inner}


async def _step_until_quiet(ctx: RunContext) -> None:
    """``step`` until nothing fires."""
    while await run_one(ctx):
        pass


class TestTheLaunchIsTold:
    """An observer is told of each firing as it goes in flight, before its transition
    function runs, and as it lands or fails: the ``Launched`` event tells it of a
    launch."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
    async def test_a_sequential_run_tells_each_launch_and_landing_and_nothing_else(self, inline):
        """Rewritten from the call once a round: the calls are the firings' two
        moments, each with the marking as the event left it."""
        net = _chain_net(2, inline=inline)
        observe, calls, launches = _in_flight_recorder()
        marks = []
        NetOperations.observe(net, observe)
        NetOperations.observe(net, lambda _event, _path, seen: marks.append(
            [list(seen.place_named(f'P{i}').tokens) for i in range(3)]))
        await Runner.run(RunContext(net=net))
        assert calls == [('Launched', {'T1'}), ('Landed', set()), ('Launched', {'T2'}), ('Landed', set())]
        assert marks == [[[], [], []], [[], [1], []], [[], [], []], [[], [], [2]]]
        assert [launch['last_landed'] for launch in launches] == [None, 'T1']

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
    async def test_step_tells_the_launch_and_the_landing(self, inline):
        net = _single_transition_net(increment, inline)
        observe, calls, launches = _in_flight_recorder()
        NetOperations.observe(net, observe)
        assert await run_one(RunContext(net=net)) == 1
        assert calls == [('Launched', {'Work'}), ('Landed', set())]
        assert launches == [{
            'tokens': {'In': [], 'Out': []},
            'counts': Counts(reserved=1, launched=1),
            'last_landed': None,
            'transition_counts': {'Work': Counts(reserved=1, launched=1)},
        }]

    @pytest.mark.asyncio
    async def test_a_launch_call_sees_the_landing_before_it(self):
        net = _chain_net(2)
        observe, _calls, launches = _in_flight_recorder()
        NetOperations.observe(net, observe)
        await _step_until_quiet(RunContext(net=net))
        assert [launch['last_landed'] for launch in launches] == [None, 'T1']

    @pytest.mark.asyncio
    async def test_a_function_on_a_thread_agrees_with_the_launch_call(self):
        holder = {}
        seen_inside = []

        def function(x: int) -> int:
            seen_inside.append(set(holder['net'].in_flight))
            return x

        net = _single_transition_net(function)
        holder['net'] = net
        observe, calls, _launches = _in_flight_recorder()
        NetOperations.observe(net, observe)
        assert await run_one(RunContext(net=net)) == 1
        assert calls == [('Launched', {'Work'}), ('Landed', set())]
        assert seen_inside == [{'Work'}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
    async def test_a_raising_transition_function_is_seen_at_launch_and_failed_and_still_raises(self, inline):
        def function(x: int) -> int:
            raise ValueError('boom')

        net = _single_transition_net(function, inline)
        observe, calls, _launches = _in_flight_recorder()
        NetOperations.observe(net, observe)
        with pytest.raises(TransitionFailedError):
            await run_one(RunContext(net=net))
        assert calls == [('Launched', {'Work'}), ('Failed', set())]
        assert net.in_flight == set()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    @pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
    @pytest.mark.parametrize("stop", [False, True], ids=["by default", "stop on failure"])
    async def test_an_observer_raising_at_a_launch_leaves_it_whole(self, inline, mode, stop):
        """An observer's failure never disturbs the launch it was told of: the launch is whole, every
        other observer is told of it, and the transition function runs and the firing
        lands. By default the run carries on to its end; attached with
        ``stop_on_failure``, the observer's error ends the run once the firing in
        flight has landed."""
        ran = []

        def function(x: int) -> int:
            ran.append(x)
            return x

        net = _single_transition_net(function, inline)
        net.record_events = True
        boom = ValueError('boom')
        raised: list = []
        others: list = []

        def observe(event, _path, _net):
            if isinstance(event, Launched) and not raised:
                raised.append(True)
                raise boom

        NetOperations.observe(net, observe, stop_on_failure=stop)
        NetOperations.observe(net, lambda event, _path, _net: others.append(type(event).__name__))
        if stop:
            with pytest.raises(ValueError) as caught:
                await Runner.run(RunContext(net=net, mode=mode))
            assert caught.value is boom
        else:
            summary = await Runner.run(RunContext(net=net, mode=mode))
            assert summary.quiesced and summary.counts == Counts(reserved=1, launched=1, landed=1)
        assert ran == [1], 'the transition function ran'
        assert net.place_named('In').tokens == [] and net.place_named('Out').tokens == [1]
        assert net.in_flight == set() and net.observer_failures == 1
        assert others == ['Launched', 'Landed'], 'the other observer told of each'
        events = net.drain_events()
        assert events[0] == Launched(1, 'Work', ANY, (LaunchedToken('x', 'In', 1, 'take'),))
        assert isinstance(events[1], Landed) and events[1].produced == (ArcToken('out', 'Out', 2),)
        assert len(events) == 2

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stop", [False, True], ids=["by default", "stop on failure"])
    async def test_an_observer_raising_at_a_landing_leaves_it_whole(self, stop):
        """An observer that fails at a landing leaves the landing made and recorded
        whole. By default the run
        carries on to its end; attached with ``stop_on_failure``, its exception ends
        the run there."""
        net = _chain_net(2)
        net.record_events = True

        def observe(event, _path, _net):
            if isinstance(event, Landed):
                raise KeyError('seen')

        NetOperations.observe(net, observe, stop_on_failure=stop)
        if stop:
            with pytest.raises(KeyError, match='seen'):
                await Runner.run(RunContext(net=net))
            assert net.place_named('P1').tokens == [1] and net.last_landed == 'T1'
            assert FiringCounts.by_transition(net)['T1'] == Counts(reserved=1, launched=1, landed=1)
            assert [type(event) for event in net.drain_events()] == [Launched, Landed], 'the record kept whole'
        else:
            await Runner.run(RunContext(net=net))
            assert net.place_named('P2').tokens == [2] and net.last_landed == 'T2'
            assert net.observer_failures == 2, 'each landing told, and each failure counted'

    @pytest.mark.asyncio
    async def test_bookkeeping_is_unchanged_by_the_launch_call(self):
        """The counts and the log are what steps gave before observers were called at
        a launch; the observer saw one launch per firing, each counted as launched and
        not yet landed."""
        net = _chain_net(3)
        net.record_events = True
        observe, calls, launches = _in_flight_recorder()
        NetOperations.observe(net, observe)
        ctx = RunContext(net=net)
        await _step_until_quiet(ctx)
        each = Counts(reserved=1, launched=1, landed=1)
        assert ctx.n_launched == 3
        assert FiringCounts.of_net(net) == Counts(reserved=3, launched=3, landed=3)
        assert FiringCounts.by_transition(net) == {'T1': each, 'T2': each, 'T3': each}
        events = net.drain_events()
        assert [type(event) for event in events] == [Launched, Landed] * 3
        assert events[0::2] == [
            Launched(1, 'T1', ANY, (LaunchedToken('x', 'P0', 1, 'take'),)),
            Launched(2, 'T2', ANY, (LaunchedToken('x', 'P1', 2, 'take'),)),
            Launched(3, 'T3', ANY, (LaunchedToken('x', 'P2', 3, 'take'),)),
        ]
        assert [(event.firing, event.transition, event.produced) for event in events[1::2]] == [
            (1, 'T1', (ArcToken('p1', 'P1', 2),)),
            (2, 'T2', (ArcToken('p2', 'P2', 3),)),
            (3, 'T3', (ArcToken('p3', 'P3', 4),)),
        ]
        assert [in_flight for _kind, in_flight in calls if in_flight] == [{'T1'}, {'T2'}, {'T3'}]
        assert [launch['counts'] for launch in launches] == [
            Counts(reserved=1, launched=1), Counts(reserved=2, launched=2, landed=1), Counts(reserved=3, launched=3, landed=2),
        ]

    @pytest.mark.asyncio
    async def test_an_inner_firing_is_told_with_the_way_down_and_the_inner_net(self):
        """Rewritten from "an inner firing has no launch call": an observer of the
        outer net, with ``inside``, is told of the inner firing's launch and landing,
        with the way down and the inner net; the outer net's own ``in_flight`` stays
        empty throughout."""
        holder = {}
        outer_in_flight = []

        def function(x: int) -> int:
            outer_in_flight.append(set(holder['outer'].in_flight))
            return x

        outer = NetOperations.build([
            Place('Shelf', _Box, [_Box(inner=_single_transition_net(function))], nested=True),
        ])
        holder['outer'] = outer
        inner = outer.place_named('Shelf').tokens[0].inner
        told = []
        NetOperations.observe(outer, lambda event, path, at: told.append(
            (type(event).__name__, path, at is inner, set(at.in_flight), set(outer.in_flight))))
        summary = await Runner.run(RunContext(net=outer), stop_after_n_firings=1)
        way = (PathStep('Shelf', 1, 'counter'),)
        assert told == [('Launched', way, True, {'Work'}, set()), ('Landed', way, True, set(), set())]
        assert outer_in_flight == [set()]
        assert summary.transition_counts == {}, 'the inner firing is not the outer net\'s'
        assert summary.counts == Counts(reserved=1, launched=1, landed=1), 'but it is the run\'s'
        assert FiringCounts.of_net(outer) == Counts()
        assert FiringCounts.by_transition(inner) == {'Work': Counts(reserved=1, launched=1, landed=1)}

    @pytest.mark.asyncio
    async def test_a_fire_command_is_told_as_it_fires(self):
        """A ``Fire``'s launch is told within the input step that applies it, and its
        landing as the run lands it, on the thread that makes the change."""
        net = _single_transition_net(increment)
        observe, calls, _launches = _in_flight_recorder()
        NetOperations.observe(net, observe)
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire('Work'))
        assert await run_one(ctx) == 1, 'the Fire, launched in the input step, took the one token'
        assert calls == [('Launched', {'Work'}), ('Landed', set())]
        assert ctx.n_launched == 1
        assert FiringCounts.by_transition(net) == {'Work': Counts(reserved=1, launched=1, landed=1)}
