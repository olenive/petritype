"""Static structure checks.

``assert_acyclic`` names token cycles at construction time; its companion
``assert_no_source_transitions`` flags transitions that consume nothing.
Together they are a static termination proof — separately each proves strictly
less, which these tests pin (an acyclic net with a source transition passes the
cycle check and fires forever anyway).
"""

import pytest

from petritype.core.events import Port
from petritype.core.net_components import (
    Arcs,
    NetCheck,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)


def _passthrough():
    async def function(x: int) -> int:
        return x

    return function


def _chain_components(n_transitions: int):
    """P0 -T1-> P1 -T2-> ... -Tn-> Pn."""
    components = [Place('P0', int, [1])]
    for i in range(1, n_transitions + 1):
        components += [
            Transition(
                f'T{i}', _passthrough(),
                inputs=[Arcs.take('x', f'P{i - 1}')],
                outputs=[Arcs.output(f"p{i}", f'P{i}')],
            ),
            Place(f'P{i}', int),
        ]
    return components


def _loop_components():
    """P1 -T1-> P2 -T2-> P1: a two-transition token loop."""
    return [
        Place('P1', int, [1]),
        Place('P2', int),
        Transition('T1', _passthrough(), inputs=[Arcs.take('x', 'P1')], outputs=[Arcs.output("p2", 'P2')]),
        Transition('T2', _passthrough(), inputs=[Arcs.take('x', 'P2')], outputs=[Arcs.output("p1", 'P1')]),
    ]


class TestAssertAcyclic:
    def test_linear_chain_passes(self):
        net = NetOperations.build(_chain_components(3))
        NetCheck.assert_acyclic(net)  # does not raise

    def test_token_loop_raises_with_the_cycle_path_named(self):
        net = NetOperations.build(_loop_components())
        with pytest.raises(ValueError, match='P1 → T1 → P2 → T2 → P1'):
            NetCheck.assert_acyclic(net)

    def test_self_loop_raises(self):
        net = NetOperations.build([
            Place('P1', int, [1]),
            Transition('T1', _passthrough(), inputs=[Arcs.take('x', 'P1')], outputs=[Arcs.output("p1", 'P1')]),
        ])
        with pytest.raises(ValueError, match='P1 → T1 → P1'):
            NetCheck.assert_acyclic(net)

    def test_diamond_is_not_a_false_positive(self):
        # Two paths converging on the same place revisit a finished node —
        # that is reconvergence, not a cycle.
        net = NetOperations.build([
            Place('P0', int, [1, 2]),
            Place('P1', int),
            Transition('T1', _passthrough(), inputs=[Arcs.take('x', 'P0')], outputs=[Arcs.output("p1", 'P1')]),
            Transition('T2', _passthrough(), inputs=[Arcs.take('x', 'P0')], outputs=[Arcs.output("p1", 'P1')]),
        ])
        NetCheck.assert_acyclic(net)  # does not raise

    def test_read_back_reference_passes(self):
        # T1's read of the downstream place moves no tokens, so the "cycle"
        # through it cannot feed itself.
        async def function(x: int, seen: int) -> int:
            return x

        net = NetOperations.build([
            Place('P0', int, [1]),
            Place('P1', int),
            Transition(
                'T1', function,
                inputs=[Arcs.take('x', 'P0'), Arcs.read('seen', 'P1')],
                outputs=[Arcs.output("p1", 'P1')],
            ),
        ])
        NetCheck.assert_acyclic(net)  # does not raise

    def test_source_transition_net_passes(self):
        # Acyclicity is not termination: a source transition consumes nothing
        # and fires forever in this perfectly acyclic net —
        # assert_no_source_transitions is the companion check that flags it.
        net = NetOperations.build(_source_components())
        NetCheck.assert_acyclic(net)  # does not raise


def _source_components():
    """A source transition (no argument arcs) feeding a place — acyclic, never quiesces."""

    async def produce() -> int:
        return 1

    return [
        Place('P1', int),
        Transition('Produce', produce, outputs=[Arcs.output("p1", 'P1')]),
    ]


class TestAssertNoSourceTransitions:
    def test_chain_passes(self):
        net = NetOperations.build(_chain_components(3))
        NetCheck.assert_no_source_transitions(net)  # does not raise

    def test_source_transition_is_flagged_by_name(self):
        net = NetOperations.build(_source_components())
        with pytest.raises(ValueError, match='Produce'):
            NetCheck.assert_no_source_transitions(net)

    def test_read_fed_transition_counts_as_source(self):
        # A read arc consumes nothing, so a transition fed only by one is
        # still a source.
        async def watch(seen: int) -> int:
            return seen

        net = NetOperations.build([
            Place('P1', int, [1]),
            Place('P2', int),
            Transition('Watch', watch, inputs=[Arcs.read('seen', 'P1')], outputs=[Arcs.output("p2", 'P2')]),
        ])
        with pytest.raises(ValueError, match='Watch'):
            NetCheck.assert_no_source_transitions(net)


class TestConstructNetExpectAcyclic:
    def test_cyclic_net_fails_at_construction(self):
        with pytest.raises(ValueError, match='cycle'):
            NetOperations.build(_loop_components(), expect_acyclic=True)

    def test_acyclic_net_constructs(self):
        net = NetOperations.build(_chain_components(3), expect_acyclic=True)
        assert net.place_named('P0').tokens == [1]


# --- through a subnet's ports ------------------------------------------------------------------


def _pipe():
    """A subnet ``In → Pass → Out``, both of them ports."""
    return NetOperations.build([
        Place('In', int, port=True),
        Place('Out', int, port=True),
        Transition('Pass', _passthrough(), inputs=[Arcs.take('x', 'In')], outputs=[Arcs.output("out", 'Out')]),
    ])


def _deeper_pipe():
    """A subnet whose way from ``In`` to ``Out`` goes through a pipe of its own:
    ``In → Down → Inner/In``, then ``Inner/Out → Up → Out``."""
    return NetOperations.build([
        Place('In', int, port=True),
        Place('Out', int, port=True),
        SubnetPlace('Inner', _pipe()),
        Transition(
            'Down', _passthrough(),
            inputs=[Arcs.take('x', 'In')],
            outputs=[Arcs.output("in", Port('Inner', 'In'))],
        ),
        Transition(
            'Up', _passthrough(),
            inputs=[Arcs.take('x', Port('Inner', 'Out'))],
            outputs=[Arcs.output("out", 'Out')],
        ),
    ])


def _back_through(subnet):
    """``Back`` takes from the subnet's ``Out`` and puts into its ``In``."""
    return [
        SubnetPlace('S', subnet),
        Transition(
            'Back', _passthrough(),
            inputs=[Arcs.take('x', Port('S', 'Out'))],
            outputs=[Arcs.output("in", Port('S', 'In'))],
        ),
    ]


class TestThroughASubnetsPorts:
    """The check follows a path through a subnet's ports, so a cycle that leaves the
    net at one port and comes back at another is found."""

    @pytest.mark.parametrize('subnet', [_pipe, _deeper_pipe], ids=['one level', 'two levels'])
    def test_a_cycle_through_a_subnet_is_found_and_named(self, subnet):
        net = NetOperations.build(_back_through(subnet()))
        with pytest.raises(ValueError) as found:
            NetCheck.assert_acyclic(net)
        assert str(found.value) == (
            "Token flow contains a cycle: Port(place='S', port='Out') → Back → Port(place='S', port='In') → "
            "(inside subnet place 'S') → Port(place='S', port='Out')"
        )
        with pytest.raises(ValueError, match='cycle'):
            NetOperations.build(_back_through(subnet()), expect_acyclic=True)

    def test_a_cycle_through_two_subnets_is_found(self):
        net = NetOperations.build([
            SubnetPlace('A', _pipe()),
            SubnetPlace('B', _deeper_pipe()),
            Transition(
                'Over', _passthrough(),
                inputs=[Arcs.take('x', Port('A', 'Out'))],
                outputs=[Arcs.output("in", Port('B', 'In'))],
            ),
            Transition(
                'Back', _passthrough(),
                inputs=[Arcs.take('x', Port('B', 'Out'))],
                outputs=[Arcs.output("in", Port('A', 'In'))],
            ),
        ])
        with pytest.raises(ValueError, match="inside subnet place 'A'.*inside subnet place 'B'|"
                                             "inside subnet place 'B'.*inside subnet place 'A'"):
            NetCheck.assert_acyclic(net)

    def test_a_pipeline_through_a_subnet_passes(self):
        net = NetOperations.build([
            Place('Start', int, [1]),
            Place('End', int),
            SubnetPlace('S', _deeper_pipe()),
            Transition(
                'Enter', _passthrough(),
                inputs=[Arcs.take('x', 'Start')],
                outputs=[Arcs.output("in", Port('S', 'In'))],
            ),
            Transition(
                'Leave', _passthrough(),
                inputs=[Arcs.take('x', Port('S', 'Out'))],
                outputs=[Arcs.output("end", 'End')],
            ),
        ], expect_acyclic=True)
        assert NetCheck.port_paths(net.subnet('S')) == {'In': ['Out'], 'Out': []}

    def test_a_way_back_inside_the_subnet_to_the_port_it_left_from_is_a_cycle(self):
        loop = NetOperations.build([
            Place('In', int, port=True),
            Place('Middle', int),
            Transition('Out', _passthrough(), inputs=[Arcs.take('x', 'In')], outputs=[Arcs.output("middle", 'Middle')]),
            Transition('Back', _passthrough(), inputs=[Arcs.take('x', 'Middle')], outputs=[Arcs.output("in", 'In')]),
        ])
        assert NetCheck.port_paths(loop) == {'In': ['In']}
        net = NetOperations.build([SubnetPlace('S', loop)])
        with pytest.raises(ValueError, match=r"Port\(place='S', port='In'\) → \(inside subnet place 'S'\) → "
                                             r"Port\(place='S', port='In'\)"):
            NetCheck.assert_acyclic(net)

    def test_a_reset_arc_or_a_survey_inside_the_subnet_leads_nowhere(self):
        """As in the net around: they move no token guaranteed."""
        for arc in (Arcs.take('xs', 'In', list_of="all"), Arcs.read('xs', 'In', list_of="all", at_least=1)):
            async def count(xs: list[int]) -> int:
                return len(xs)

            subnet = NetOperations.build([
                Place('In', int, port=True),
                Place('Out', int, port=True),
                Transition('Pass', count, inputs=[arc], outputs=[Arcs.output("out", 'Out')]),
            ])
            assert NetCheck.port_paths(subnet) == {'In': [], 'Out': []}
            NetCheck.assert_acyclic(NetOperations.build(_back_through(subnet)))

    def test_a_cycle_inside_a_subnet_through_none_of_its_ports_is_the_subnets_own(self):
        inner = NetOperations.build([
            Place('In', int, port=True), *_loop_components(),
        ])
        NetCheck.assert_acyclic(
            NetOperations.build([SubnetPlace('S', inner)])
        )  # does not raise
        with pytest.raises(ValueError, match='P1 → T1 → P2 → T2 → P1'):
            NetCheck.assert_acyclic(inner)
