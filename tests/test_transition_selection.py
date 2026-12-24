"""Tests for the net's transition selector, alone and beside the transitions' guards
and priorities, and for the tie-break that chooses without one."""

import asyncio

import pytest
from petritype.core.filters import Guards
from petritype.core.net_components import (
    Arcs,
    NetParams,
    Transition,
    Place,
    NetOperations,
)
from petritype.core.priorities import Selectors
from firing_helpers import fire_and_land


class TestTransitionSelector:
    """Tests for the transition_selector field on Net."""

    def test_transition_selector_optional(self):
        """Test that transition_selector is optional and defaults to None."""
        net = NetOperations.build([
            Place('Input', int, [1]),
            Transition('Test', lambda x: x + 1, inputs=[Arcs.take('x', 'Input')]),
        ])
        assert net.transition_selector is None

    def test_transition_selector_is_given_when_the_net_is_built(self):
        """A net's one selector is given when it is built, made by ``Selectors``; a
        bare function is refused."""
        def my_selector(names):
            return names[0]

        net_nodes = [
            Place('Input', int, [1]),
            Transition('Test', lambda x: x + 1, inputs=[Arcs.take('x', 'Input')]),
        ]
        selector = Selectors.function(my_selector)
        net = NetOperations.build(net_nodes, transition_selector=selector)

        assert net.transition_selector == selector and net.transition_selector.function == "my_selector"
        with pytest.raises(TypeError, match="not a bare function"):
            NetOperations.build([Place('Input', int, [1])], transition_selector=my_selector)


class TestExecuteNetWithSelector:
    """Tests for execute_net with custom transition selectors."""

    @pytest.mark.asyncio
    async def test_default_behavior_preserved(self):
        """Test that default behavior works when no selector provided."""
        def increment(x: int) -> int:
            return x + 1

        net = NetOperations.build([
            Place('Input', int, [1, 2, 3]),
            Transition('Inc', increment, inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output("output", 'Output')]),
            Place('Output', int),
        ])

        # Execute with default selector
        fired = await fire_and_land(net, times=1)
        updated_net = net

        assert fired == 1
        assert len(updated_net.place_named('Input').tokens) == 2
        assert len(updated_net.place_named('Output').tokens) == 1
        # Tokens are consumed FIFO (oldest first): 1 -> 2
        assert updated_net.place_named('Output').tokens[0] == 2
        assert updated_net.place_named('Input').tokens == [2, 3]

    @pytest.mark.asyncio
    async def test_the_nets_selector_chooses_among_the_names_in_declared_order(self):
        """The selector is handed the names of the transitions it chooses among, in
        declared order, and the one it answers fires."""
        offered: list[list[str]] = []

        def last_offered(names):
            offered.append(list(names))
            return names[-1]

        net = _inc_dec_net(Selectors.function(last_offered), tokens=[5])
        fired = await fire_and_land(net, times=1)
        updated_net = net

        assert fired == 1
        assert offered == [['Inc', 'Dec']]
        assert updated_net.place_named('Output').tokens == [4]

    @pytest.mark.asyncio
    async def test_a_selector_that_declines_is_an_error_and_nothing_fires(self):
        """A selector answers one of the names it is handed: declining, with ``None``,
        is an error before launch."""
        def declines(names):
            return None

        net = _inc_dec_net(Selectors.function(declines), tokens=[1, 2, 3])

        with pytest.raises(ValueError, match="the selector 'declines' declined among \\['Inc', 'Dec'\\]"):
            await fire_and_land(net, times=10)

        assert net.place_named('Input').tokens == [1, 2, 3]
        assert net.place_named('Output').tokens == []

    @pytest.mark.asyncio
    async def test_a_selector_is_handed_the_parameters_it_asks_for(self):
        """Each argument after the first names a parameter of the net, handed as it
        stands at each choice."""
        def favourite(names, chosen):
            return chosen

        net = _inc_dec_net(Selectors.function(favourite), tokens=[5, 5], params={'chosen': 'Dec'})

        await fire_and_land(net, times=1)
        NetParams.set(net, 'chosen', 'Inc')
        await fire_and_land(net, times=1)

        assert net.place_named('Output').tokens == [4, 6]

    def test_selector_returning_a_transition_not_offered_raises(self):
        def f(x: int) -> int:
            return x

        t1 = Transition("T1", f, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("out", "Out")])
        t2 = Transition("T2", f, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("out", "Out")])
        net = NetOperations.build(
            [
                Place("A", int, tokens=[1]),
                Place("B", int),
                Place("Out", int),
                t1,
                t2,
            ],
            transition_selector=Selectors.function(lambda names: "T2", name="always_t2"),
        )
        with pytest.raises(ValueError, match="answered 'T2', which is not among the transitions it was handed"):
            asyncio.run(fire_and_land(net, times=1))
        assert net.place_named("A").tokens == [1]


def _inc_dec_net(selector, tokens, params=None):
    """``Inc`` then ``Dec``, each taking from ``Input`` into ``Output``, under ``selector``."""
    def increment(x: int) -> int:
        return x + 1

    def decrement(x: int) -> int:
        return x - 1

    return NetOperations.build([
        Place('Input', int, list(tokens)),
        Transition(
            'Inc', increment,
            inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output("output", 'Output')],
        ),
        Transition(
            'Dec', decrement,
            inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output("output", 'Output')],
        ),
        Place('Output', int),
    ], transition_selector=selector, params=params)


class TestSelectorBesideGuardsAndPriorities:
    """A net's selector beside the transitions' guards and priorities."""

    @pytest.mark.asyncio
    async def test_selector_is_offered_only_the_transitions_whose_guard_passes(self):
        """``Inc``'s guard passes no token, so the selector is offered ``Dec`` alone."""
        def increment(x: int) -> int:
            return x + 1

        def decrement(x: int) -> int:
            return x - 1

        def passes_none(x: int) -> bool:
            return False

        offered: list[list[str]] = []

        def recording_selector(names):
            offered.append(list(names))
            return names[0]

        net = NetOperations.build([
            Place('Input', int, [1]),
            Transition(
                'Inc', increment, guard=Guards.function(passes_none),
                inputs=[Arcs.take('x', 'Input')],
                outputs=[Arcs.output("output", 'Output')],
            ),
            Transition(
                'Dec', decrement,
                inputs=[Arcs.take('x', 'Input')],
                outputs=[Arcs.output("output", 'Output')],
            ),
            Place('Output', int),
        ], transition_selector=Selectors.function(recording_selector))

        fired = await fire_and_land(net, times=1)
        updated_net = net

        assert offered[0] == ['Dec']
        assert fired == 1
        assert updated_net.place_named('Output').tokens == [0]

    @pytest.mark.asyncio
    async def test_the_selector_is_offered_only_the_highest_priority(self):
        """``Dec`` and ``Same``, of priority 10, hold ``Inc``, of priority 1, back: the
        selector is offered the two of them, which share one priority, and no
        priority value."""
        offered: list[list[str]] = []

        def last_offered(names):
            offered.append(list(names))
            return names[-1]

        net = NetOperations.build([
            Place('Input', int, [5]),
            Transition(
                'Inc', lambda x: x + 1, priority=1,
                inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output("output", 'Output')],
            ),
            Transition(
                'Dec', lambda x: x - 1, priority=10,
                inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output("output", 'Output')],
            ),
            Transition(
                'Same', lambda x: x, priority=10,
                inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output("output", 'Output')],
            ),
            Place('Output', int),
        ], transition_selector=Selectors.function(last_offered))

        fired = await fire_and_land(net, times=1)
        updated_net = net

        assert fired == 1
        assert offered == [['Dec', 'Same']]
        assert updated_net.place_named('Output').tokens == [5]

    def test_a_selector_asking_for_the_net_is_refused_at_build(self):
        """A selector is handed names and the parameters it asks for, never the net, so
        it cannot read the marking: an argument naming no parameter is refused."""
        def two_in_the_pool(names, net):
            return names[0] if len(net.place_named('Pool').tokens) >= 2 else None

        with pytest.raises(ValueError, match="the net's selector 'two_in_the_pool' asks for 'net', which is no parameter"):
            NetOperations.build([
                Place('Pool', int, [1]),
                Transition(
                    'Process', lambda x: x * 2,
                    inputs=[Arcs.take('x', 'Pool')], outputs=[Arcs.output("output", 'Output')],
                ),
                Place('Output', int),
            ], transition_selector=Selectors.function(two_in_the_pool))


def _two_way_tie_net(tie_break=None, first_priority=0, last_priority=0, selector=None):
    """'First' and 'Last' both consume from the same place; 'First' is defined first."""
    kwargs = {} if tie_break is None else {'tie_break': tie_break}
    kwargs['transition_selector'] = selector
    return NetOperations.build([
        Place('Input', int, [1]),
        Transition(
            'First', lambda x: x + 1, priority=first_priority,
            inputs=[Arcs.take('x', 'Input')],
            outputs=[Arcs.output("first_out", 'First Out')],
        ),
        Place('First Out', int),
        Transition(
            'Last', lambda x: x + 1, priority=last_priority,
            inputs=[Arcs.take('x', 'Input')],
            outputs=[Arcs.output("last_out", 'Last Out')],
        ),
        Place('Last Out', int),
    ], **kwargs)


def _three_stage_pipeline(log, tie_break=None):
    """Source -(Stage1)-> A -(Stage2)-> B -(Stage3)-> Sink, seeded with three tokens."""
    def stage(name):
        def function(x: int) -> int:
            log.append(name)
            return x
        return function

    kwargs = {} if tie_break is None else {'tie_break': tie_break}
    return NetOperations.build([
        Place('Source', int, [1, 2, 3]),
        Transition('Stage1', stage('Stage1'), inputs=[Arcs.take('x', 'Source')], outputs=[Arcs.output("a", 'A')]),
        Place('A', int),
        Transition('Stage2', stage('Stage2'), inputs=[Arcs.take('x', 'A')], outputs=[Arcs.output("b", 'B')]),
        Place('B', int),
        Transition('Stage3', stage('Stage3'), inputs=[Arcs.take('x', 'B')], outputs=[Arcs.output("sink", 'Sink')]),
        Place('Sink', int),
    ], **kwargs)


class TestTieBreak:
    """Tests for Net.tie_break, which chooses when the net has no selector."""

    def test_default_is_first_declared(self):
        assert _two_way_tie_net().tie_break == "first_declared"

    def test_invalid_value_rejected(self):
        with pytest.raises(ValueError):
            _two_way_tie_net(tie_break="random")

    @pytest.mark.asyncio
    async def test_default_picks_first_defined_on_tie(self):
        net = _two_way_tie_net()
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.last_landed == 'First'

    @pytest.mark.asyncio
    async def test_last_declared_picks_last_defined_on_tie(self):
        net = _two_way_tie_net(tie_break="last_declared")
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.last_landed == 'Last'

    @pytest.mark.asyncio
    async def test_last_declared_still_honours_priority(self):
        net = _two_way_tie_net(tie_break="last_declared", first_priority=5)
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.last_landed == 'First'

    @pytest.mark.asyncio
    async def test_custom_selector_ignores_tie_break(self):
        net = _two_way_tie_net(
            tie_break="last_declared", selector=Selectors.function(lambda names: names[0], name="first"),
        )
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.last_landed == 'First'

    @pytest.mark.asyncio
    async def test_first_declared_runs_pipeline_in_batches(self):
        log = []
        fired = await fire_and_land(_three_stage_pipeline(log), times=100)
        assert fired == 9
        assert log == ['Stage1'] * 3 + ['Stage2'] * 3 + ['Stage3'] * 3

    @pytest.mark.asyncio
    async def test_last_declared_runs_pipeline_in_flow_order(self):
        log = []
        net = _three_stage_pipeline(log, tie_break="last_declared")
        fired = await fire_and_land(net, times=100)
        assert fired == 9
        assert log == ['Stage1', 'Stage2', 'Stage3'] * 3
        assert net.place_named('Sink').tokens == [1, 2, 3]
