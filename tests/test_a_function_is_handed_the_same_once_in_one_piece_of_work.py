"""A guard, a priority function and a binding function are never asked twice with the same
inputs within one piece of work, a choice, a step, a round of a run or a reading, though a
change marks their transition in between (``rules/nets-and-tokens.md`` 14): the answer, or
the failure, stands. A function given to one transition as one given to several
(``test_a_function_two_transitions_share_is_asked_once.py``), and as a filter. A change that
reaches what it was handed asks it again, and so does the next piece of work.

Each function records what it is handed. ``First``'s function makes the change as it launches
within a step, before ``T`` is chosen."""

from typing import Any, Callable

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Clock, ExecutionMode, ExternalState, Filters, Guards, NestedNets, Net, NetOperations,
    Place, Priorities, RunContext, Runner, Timings, Transition, TransitionStatuses,
)
from petritype.core.net_components import NetParams
from tests.test_a_function_two_transitions_share_is_asked_once import KINDS, Shared, as_first_launches, first, go
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import MINUTE, NINE

pytestmark = [pytest.mark.counts_calls, pytest.mark.asyncio]

DOOR = ExternalState(what="the door")
MODES = pytest.mark.parametrize("mode", list(ExecutionMode))


# Yes, the oldest token, or the priority First has too.
SAYS: dict[str, Callable[[Any], Any]] = {"guard": lambda x: True, "priority": lambda x: 0, "binding": lambda x: True}


def both(x: int, y: int) -> None:
    return None


def net_of(function: Shared, **given: Any) -> Net:
    """``First``, and ``T``, which takes ``x`` of ``S``, all that ``function`` is handed, and
    ``y`` of ``R``."""
    return NetOperations.build([
        *go(), Place("S", int, [5, 6]), Place("R", int, [1]),
        Transition("T", both, inputs=[Arcs.take("x", "S"), Arcs.take("y", "R")], inline=True, **function.given(), **given),
    ], exposed=True)


@pytest.mark.parametrize("external", [False, True], ids=["", "it reads external state"])
@pytest.mark.parametrize("kind", KINDS)
async def test_a_change_beside_what_it_was_handed_asks_it_nothing_again_within_a_step(kind: str, external: bool):
    function = Shared(kind, SAYS[kind])
    net = net_of(function, **({"reads_external_state": DOOR} if external else {}))
    as_first_launches(net, lambda: NestedNets.put(net, "R", [2]))
    assert [firing.transition for firing in await NetOperations.step(net)][:2] == ["First", "T"]
    handed = function.drained()
    assert handed[0] == first(function, [5, 6]) and len(handed) == len(set(handed)), handed


@MODES
@pytest.mark.parametrize("kind", KINDS)
async def test_nor_within_a_round_of_a_run(kind: str, mode: ExecutionMode):
    """A round of a concurrent run chooses First and T, one of a sequential run First alone:
    the round after it is another piece of work, which the change reaches."""
    function = Shared(kind, SAYS[kind])
    net = net_of(function)
    as_first_launches(net, lambda: NestedNets.put(net, "R", [2]))
    await Runner.run(RunContext(net=net, mode=mode))
    assert net.place("S").tokens == []
    handed = function.drained()
    again = [first(function, [5, 6])] if mode == ExecutionMode.SEQUENTIAL else []
    assert handed == [first(function, [5, 6]), *again, first(function, [6])]


@pytest.mark.parametrize("kind", ["guard", "priority"])
async def test_a_token_put_behind_the_one_it_was_handed_asks_it_nothing_again(kind: str):
    function = Shared(kind, SAYS[kind])
    net = net_of(function)
    as_first_launches(net, lambda: NestedNets.put(net, "S", [7]))
    assert [firing.transition for firing in await NetOperations.step(net)] == ["First", "T"]
    assert function.drained() == [5]


@pytest.mark.parametrize("kind", KINDS)
async def test_a_step_that_meets_its_failure_asks_once_and_the_next_piece_of_work_asks_again(kind: str):
    """That one failure stands for every transition that asks is held where two share it."""
    broken = [True]
    error = RuntimeError("the scale is broken")

    def scale(x: int) -> int:
        if broken[0]:
            broken[0] = False
            raise error
        return SAYS[kind](x)

    function = Shared(kind, scale)
    net = net_of(function)
    as_first_launches(net, lambda: NestedNets.put(net, "R", [2]))
    with pytest.raises(RuntimeError) as raised:
        await NetOperations.step(net)
    assert raised.value is error
    assert function.drained() == [first(function, [5, 6])]
    assert TransitionStatuses.of_net(net)["T"].enabling.enabled
    assert function.drained() == [first(function, [5, 6])]


@pytest.mark.parametrize("kind", KINDS)
async def test_the_next_piece_of_work_asks_again_what_reads_external_state(kind: str):
    function = Shared(kind, SAYS[kind])
    net = net_of(function, reads_external_state=DOOR)
    for _reading in range(2):
        TransitionStatuses.of_net(net)
        assert function.drained() == [first(function, [5, 6])]


# --- a change that reaches what it was handed -------------------------------------------------------


@pytest.mark.parametrize("name, expected", [("most", [(5, 9), (5, 8)]), ("other", [(5, 9)])])
async def test_a_parameter_it_reads_asks_it_again_and_another_does_not(name: str, expected: list[tuple[int, int]]):
    asked: list[tuple[int, int]] = []

    def under(x: int, most: int) -> bool:
        asked.append((x, most))
        return x < most

    def weight(x: int, other: int) -> int:
        return 0 * other

    net = NetOperations.build([*go(), Place("S", int, [5]), Transition(
        "T", lambda x: None, inputs=[Arcs.take("x", "S")], inline=True, guard=Guards.function(under),
        priority=Priorities.function(weight),
    )], params={"most": 9, "other": 0}, exposed=True)
    as_first_launches(net, lambda: NetParams.set(net, name, 8))
    await NetOperations.step(net)
    assert asked == expected


async def test_a_net_it_was_handed_that_changes_asks_it_again():
    asked: list[int] = []

    def empty(net: Net) -> bool:
        asked.append(len(net.place("Bays").tokens))
        return asked[-1] == 0

    def look(net: Net) -> None:
        return None

    held = NetOperations.build([Place("Bays", int, port=True)])
    net = NetOperations.build([
        *go(), Place("Nets", Net, [held], nested=True, stepping="passive"),
        Transition("T", look, inputs=[Arcs.read("net", "Nets")], inline=True, guard=Guards.function(empty)),
    ], exposed=True)
    as_first_launches(net, lambda: NestedNets.put(held, "Bays", [7]))
    assert [firing.transition for firing in await NetOperations.step(net)] == ["First"]
    assert asked == [0, 1]


async def test_a_binding_function_handed_more_tokens_is_asked_again():
    asked: list[tuple[int, ...]] = []

    def oldest(x: Candidates[int]) -> dict[str, list[int]]:
        asked.append(tuple(x))
        return {"x": list(x)[:1]}

    net = NetOperations.build([*go(), Place("S", int, [5]), Transition(
        "T", lambda x: None, inputs=[Arcs.take("x", "S")], inline=True, binding_function=BindingFunctions.function(oldest),
    )], exposed=True)
    as_first_launches(net, lambda: NestedNets.put(net, "S", [6]))
    await NetOperations.step(net)
    assert asked[:2] == [(5,), (5, 6)] and len(asked) == len(set(asked))


# --- a timed transition, noted as a change is made ----------------------------------------------------


async def test_a_timed_transition_is_noted_by_the_parameter_as_it_is_set():
    """Between two calls: the noting reads no answer the old parameter gave."""
    def under(x: int, most: int) -> bool:
        return x < most

    net = NetOperations.build([Place("S", int, [5]), Transition(
        "T", lambda x: None, inputs=[Arcs.take("x", "S")], inline=True, timing=Timings.after(MINUTE),
        guard=Guards.function(under),
    )], params={"most": 9}, clock=Clock.simulated(NINE))
    for most, enabled in ((3, False), (8, True), (2, False)):
        NetParams.set(net, "most", most)
        assert (NetOperations.next_due(net) is not None) == enabled


@pytest.mark.parametrize("kind", ["guard", "filter"])
async def test_a_timed_transition_is_noted_by_the_net_it_reads_as_that_changes(kind: str):
    def empty(net: Net) -> bool:
        return not net.place("Bays").tokens

    def look(net: Net) -> None:
        return None

    function = {"guard": Guards.function(empty)} if kind == "guard" else {}
    kept = {"filter": Filters.function(empty)} if kind == "filter" else {}
    held = NetOperations.build([Place("Bays", int, port=True)], exposed=True)
    net = NetOperations.build([
        Place("Nets", Net, [held], nested=True, stepping="passive"),
        Transition("T", look, inputs=[Arcs.read("net", "Nets", **kept)], inline=True, timing=Timings.after(MINUTE), **function),
    ], exposed=True, clock=Clock.simulated(NINE))
    assert NetOperations.next_due(net) is not None
    NestedNets.put(held, "Bays", [7])
    assert NetOperations.next_due(net) is None
