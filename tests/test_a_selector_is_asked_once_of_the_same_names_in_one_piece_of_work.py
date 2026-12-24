"""A selector is asked once for the same names and parameters within one piece of work,
a fire, a step or a round of a run, and no state told asks it (``rules/nets-and-tokens.md``
14, ``rules/firing.md`` 1): after each launch of a step the net chooses again, and asks
again where the names it offers have changed.

The selector here records what it is handed. ``A`` and ``B`` each have two tokens and may
fire twice at once, and it answers the last of those offered. The Rust library's test of
the same name holds the same calls. The kept answers are not checked here
(``counts_calls``), since the check asks the functions too."""

import asyncio
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, ExecutionMode, Net, NetOperations, Place, RunContext, Runner, Selectors, Transition, TransitionStatuses,
)
from petritype.core.net_components import KeptAnswers, NestedNets, Selection

pytestmark = pytest.mark.counts_calls

BOTH, A_ALONE = "A,B in spring", "A in spring"


def last(names: list[str]) -> Any:
    return names[-1]


def bench(answer: Callable[[list[str]], Any] = last) -> tuple[Net, list[str]]:
    """The net, and what its selector was asked, in order."""
    asked: list[str] = []

    def pick(names: list[str], season: str) -> Any:
        asked.append(f"{','.join(names)} in {season}")
        return answer(names)

    net = NetOperations.build([
        *(Place(f"For {name}", int, [1, 2]) for name in "AB"),
        *(Transition(name, lambda n: None, inline=True, auto_concurrency=2, inputs=[Arcs.take("n", f"For {name}")])
          for name in "AB"),
    ], transition_selector=Selectors.function(pick), params={"season": "spring"}, exposed=True)
    return net, asked


def test_one_fire_asks_it_once_and_the_next_fire_again():
    net, asked = bench()

    async def go() -> None:
        for fires in (1, 2):
            assert await NetOperations.fire(net) is not None
            assert asked == [BOTH] * fires

    asyncio.run(go())


def test_a_state_of_every_transition_asks_it_nothing():
    net, asked = bench()
    assert len(TransitionStatuses.of_net(net)) == 2
    NetOperations.waiting(net)
    assert asked == []


def test_one_step_asks_it_once_for_each_list_of_names():
    """Four launches, and two lists of names."""
    net, asked = bench()
    assert [each.transition for each in asyncio.run(NetOperations.step(net))] == ["B", "B", "A", "A"]
    assert asked == [BOTH, A_ALONE]


@pytest.mark.parametrize("mode, expected", [
    (ExecutionMode.SEQUENTIAL, [BOTH, BOTH, A_ALONE, A_ALONE]),  # a round for each firing
    (ExecutionMode.CONCURRENT, [BOTH, A_ALONE]),
])
def test_one_round_of_a_run_asks_it_once_for_each_list_of_names(mode, expected):
    net, asked = bench()
    asyncio.run(Runner.run(RunContext(net=net, mode=mode)))
    assert net.place("For A").tokens == net.place("For B").tokens == []
    assert asked == expected


def test_a_parameter_set_within_a_piece_of_work_asks_it_again():
    net, asked = bench()
    KeptAnswers.begin(net)
    offered = list(net.transitions)
    assert [Selection.pick(net, offered).name for _ in range(2)] == ["B", "B"] and asked == [BOTH]
    NestedNets.set_param(net, "season", "autumn")
    assert Selection.pick(net, offered).name == "B"
    assert asked == [BOTH, "A,B in autumn"]


def broken(names: list[str]) -> Any:
    raise RuntimeError("no choice today")


@pytest.mark.parametrize("answer, said", [
    (broken, "no choice today"),
    (lambda names: None, "declined among"),
    (lambda names: "C", "which is not among the transitions"),
], ids=["it raises", "it declines", "it answers what it was not offered"])
def test_a_failure_stands_as_an_answer_does(answer: Callable[[list[str]], Any], said: str):
    net, asked = bench(answer)
    KeptAnswers.begin(net)
    met: list[Optional[str]] = []
    for _look in range(2):
        with pytest.raises((RuntimeError, ValueError), match=said) as error:
            Selection.pick(net, list(net.transitions))
        met.append(str(error.value))
    assert met[0] == met[1] and asked == [BOTH]
    KeptAnswers.begin(net)
    with pytest.raises((RuntimeError, ValueError)):
        Selection.pick(net, list(net.transitions))
    assert asked == [BOTH, BOTH], "a new piece of work asks it again"


def test_what_a_selector_does_to_the_list_it_is_handed_changes_no_answer_kept():
    def pops(names: list[str]) -> str:
        return names.pop()

    net, asked = bench(pops)
    assert [each.transition for each in asyncio.run(NetOperations.step(net))] == ["B", "B", "A", "A"]
    assert asked == [BOTH, A_ALONE]
