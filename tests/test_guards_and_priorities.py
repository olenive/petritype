"""Tests for the per-transition `guard` and `priority`.

`guard` is engine-level semantics: a ``Guard`` made by ``Guards``, a condition on
the tokens the transition's input arcs would hand it and on the net's parameters,
asked in the search for a binding alongside token availability, in every execution
mode (sequential and both concurrent runner loops). `priority` is a finite number, 0
unless declared, or a ``Priority`` made by ``Priorities``, asked of the tokens its
arcs would hand it and of the net's parameters: an enabled transition of higher
priority holds lower ones back, and the net's tie-break chooses among those left, so
nets without priorities keep the old first-enabled behaviour.
"""

import asyncio

import pytest

from petritype.core.filters import Guards
from petritype.core.priorities import Priorities, Selectors
from petritype.core.net_components import (
    Arcs,
    Counts,
    FiringCounts,
    NetOperations,
    NetParams,
    Transition,
    Place,
)
from petritype.runtime import ExecutionMode, RunContext, Runner, SwitchOff
from firing_helpers import fire_and_land


def increment(x: int) -> int:
    return x + 1


def _relay_net(tokens=(1, 2, 3), params=None, **transition_kwargs):
    """In -(Increment)-> Out with ``tokens`` in In, three by default."""
    return NetOperations.build([
        Place('In', int, list(tokens)),
        Transition(
            'Increment', increment, **transition_kwargs,
            inputs=[Arcs.take('x', 'In')],
            outputs=[Arcs.output("out", 'Out')],
        ),
        Place('Out', int),
    ], params=params)


def passes_none(x: int) -> bool:
    return False


def _two_lane_net(first_kwargs=None, second_kwargs=None, a_tokens=(1,), b_tokens=(1,), params=None):
    """Two independent lanes; the 'First' transition is defined before 'Second'."""
    return NetOperations.build([
        Place('A', int, list(a_tokens)),
        Transition(
            'First', increment, **(first_kwargs or {}),
            inputs=[Arcs.take('x', 'A')],
            outputs=[Arcs.output("a_out", 'A Out')],
        ),
        Place('A Out', int),
        Place('B', int, list(b_tokens)),
        Transition(
            'Second', increment, **(second_kwargs or {}),
            inputs=[Arcs.take('x', 'B')],
            outputs=[Arcs.output("b_out", 'B Out')],
        ),
        Place('B Out', int),
    ], params=params)


class TestGuard:
    """A guard that passes no choice of tokens means "not enabled", indistinguishable
    from missing tokens."""

    @pytest.mark.asyncio
    async def test_failing_guard_makes_the_transition_not_enabled(self):
        net = _relay_net(guard=Guards.function(passes_none))
        fired = await fire_and_land(net, times=None)
        assert fired == 0
        assert net.place_named('In').tokens == [1, 2, 3]
        assert net.place_named('Out').tokens == []

    @pytest.mark.asyncio
    async def test_guard_is_asked_of_the_live_tokens_and_the_parameter_as_it_stands(self):
        # The oldest token, 3, is not below the limit, so each firing takes the next one
        # that is; the run ends with 3 still in place, not when the tokens run out, and
        # once the limit is raised 3 fires too.
        def below(x: int, limit: int) -> bool:
            return x < limit

        net = _relay_net(tokens=(3, 1, 2), params={"limit": 3}, guard=Guards.function(below))
        fired = await fire_and_land(net, times=None)
        assert fired == 2
        assert net.place_named('In').tokens == [3]
        assert net.place_named('Out').tokens == [2, 3]
        NetParams.set(net, "limit", 4)
        fired = await fire_and_land(net, times=None)
        assert fired == 1
        assert net.place_named('In').tokens == []
        assert net.place_named('Out').tokens == [2, 3, 4]

    @pytest.mark.asyncio
    async def test_guard_applies_in_the_concurrent_runner(self):
        # The concurrent runner has its own enabled-discovery sweep; a guarded
        # transition must not be launched there either.
        net = _relay_net(guard=Guards.function(passes_none))
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        await Runner.run_to_completion(ctx)
        assert net.place_named('In').tokens == [1, 2, 3]
        assert net.place_named('Out').tokens == []


class TestPriority:
    """The highest-priority enabled transition fires first."""

    @pytest.mark.asyncio
    async def test_higher_priority_fires_before_definition_order(self):
        net = _two_lane_net(second_kwargs={'priority': 1})
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.place_named('B Out').tokens == [2]
        assert net.place_named('A Out').tokens == []

    @pytest.mark.asyncio
    async def test_without_priorities_definition_order_wins(self):
        net = _two_lane_net()
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.place_named('A Out').tokens == [2]
        assert net.place_named('B Out').tokens == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("scale, fires", [(1, 'Second'), (-1, 'First')])
    async def test_a_priority_function_is_handed_its_arcs_token_and_a_parameter(self, scale, fires):
        # Priority = the token times the parameter: Second's token 5 beats First's 1
        # at scale 1, and loses at scale -1.
        def size(x, scale):
            return float(x * scale)

        net = _two_lane_net(
            first_kwargs={'priority': Priorities.function(size)},
            second_kwargs={'priority': Priorities.function(size)},
            b_tokens=(5,), params={'scale': scale},
        )
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert FiringCounts.by_transition(net)[fires] == Counts(reserved=1, launched=1, landed=1)
        assert sum(count.launched for count in FiringCounts.by_transition(net).values()) == 1


class TestAGuardAndAPriorityAreHandedWhatTheTransitionFunctionIs:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read], ids=["take", "read"])
    @pytest.mark.parametrize("list_of, handed", [(None, 1), (1, [1]), (2, [1, 2])],
                             ids=["one token", "a list of one", "a list of two"])
    async def test_one_token_or_a_list_as_the_arc_declares(self, make, list_of, handed):
        seen: dict[str, list] = {"guard": [], "priority": [], "function": []}

        def guard(x) -> bool:
            seen["guard"].append(x)
            return True

        def priority(x) -> float:
            seen["priority"].append(x)
            return 1.0

        def one(x: int) -> int:
            seen["function"].append(x)
            return 0

        def listed(x: list[int]) -> int:
            seen["function"].append(x)
            return 0

        net = NetOperations.build([
            Place('In', int, [1, 2, 3]),
            Place('Out', int),
            Transition(
                'T', one if list_of is None else listed, inputs=[make('x', 'In', list_of=list_of)],
                outputs=[Arcs.output('out', 'Out')], guard=Guards.function(guard),
                priority=Priorities.function(priority),
            ),
        ])
        assert await fire_and_land(net, times=1) == 1
        assert seen["function"] == [handed]
        assert seen["guard"] and all(each == handed for each in seen["guard"]), seen["guard"]
        assert seen["priority"] and all(each == handed for each in seen["priority"]), seen["priority"]


def _shared_input_net(names, priorities=None, **net_kwargs):
    """One 'In' place (single token) feeding every named transition, in the given
    definition order; each transition deposits to its own '<name> Out' place, so
    exactly one of them can fire."""
    priorities = priorities or {}
    components = [Place('In', int, [1])]
    for name in names:
        components += [
            Transition(
                name, increment, priority=priorities.get(name, 0),
                inputs=[Arcs.take('x', 'In')],
                outputs=[Arcs.output(f"{name.lower()}_out", f'{name} Out')],
            ),
            Place(f'{name} Out', int),
        ]
    return NetOperations.build(components, **net_kwargs)


async def _run_once_with_switched_off(net, *switched_off):
    """Switch transitions off through the inbox (the real SwitchOff path), then fire once."""
    inbox = asyncio.Queue()
    for name in switched_off:
        inbox.put_nowait(SwitchOff(name))
    return await Runner.run(RunContext(net=net, inbox=inbox), stop_after_n_firings=1)


class TestRunnerSwitchOffKeepsSelectionPolicy:
    """Switching a transition off must only remove it from the candidates: priority, the
    net's selector and tie_break still decide among the rest."""

    @pytest.mark.asyncio
    async def test_priority_still_ranks_the_switched_on(self):
        net = _shared_input_net(['A', 'B', 'C'], priorities={'C': 1})
        summary = await _run_once_with_switched_off(net, 'A')
        assert summary.transition_counts == {'C': Counts(reserved=1, launched=1, landed=1)}

    @pytest.mark.asyncio
    async def test_custom_selector_still_chooses_among_the_switched_on(self):
        net = _shared_input_net(
            ['A', 'B', 'C'], transition_selector=Selectors.function(lambda names: names[-1], name="last"),
        )
        summary = await _run_once_with_switched_off(net, 'C')
        assert summary.transition_counts == {'B': Counts(reserved=1, launched=1, landed=1)}

    @pytest.mark.asyncio
    async def test_tie_break_still_applies_to_the_switched_on(self):
        net = _shared_input_net(['A', 'B', 'C', 'D'], tie_break="last_declared")
        summary = await _run_once_with_switched_off(net, 'A')
        assert summary.transition_counts == {'D': Counts(reserved=1, launched=1, landed=1)}

    @pytest.mark.asyncio
    async def test_everything_switched_off_fires_nothing(self):
        net = _shared_input_net(['A', 'B'])
        summary = await _run_once_with_switched_off(net, 'A', 'B')
        assert summary.counts == Counts() and summary.transition_counts == {}
        assert net.place_named('In').tokens == [1]


async def _fire_once(net, how):
    if how == "execute_net":
        await fire_and_land(net)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)), stop_after_n_firings=1)


class TestAPriorityIsAFiniteNumber:
    """A priority is a finite number. A declared one that is not, an infinity or NaN
    among them, is refused when the transition is made; a function's answer that is
    not is an error before launch, naming the transition, and whatever asked fails, as
    when a priority raises. A NaN, which compares false with every number, would make
    the pick depend on the order of declaration. The protocol runner leaves
    ``priority`` out for such a function (``tests/test_runner_owner.py``)."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("how", ["execute_net", "sequential", "concurrent"])
    @pytest.mark.parametrize("tie_break", ["first_declared", "last_declared", "round_robin"])
    @pytest.mark.parametrize("nan_on", ["A", "B"])
    @pytest.mark.parametrize("answer", [float("nan"), float("inf")])
    async def test_whatever_asked_fails_and_nothing_fires(self, how, tie_break, nan_on, answer):
        net = _shared_input_net(
            ['A', 'B'], priorities={nan_on: Priorities.function(lambda x: answer, name="broken")}, tie_break=tie_break,
        )
        with pytest.raises(ValueError, match=f"the priority of transition '{nan_on}', 'broken', answered {answer!r}"):
            await _fire_once(net, how)
        assert net.place_named('In').tokens == [1] and FiringCounts.of_net(net) == Counts()

    @pytest.mark.parametrize("declared", [float("inf"), float("-inf"), float("nan"), True, "5", None])
    def test_a_declared_priority_that_is_no_finite_number_is_refused(self, declared):
        with pytest.raises(ValueError, match="the priority of transition 'A' is .*; it is a finite number"):
            _shared_input_net(['A'], priorities={'A': declared})
