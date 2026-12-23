"""Working out how many times a batch firing does its transition, and an enabling
degree, sets each firing's tokens aside and searches again. What was set aside is not
gone through again at each search, so the work grows with the tokens, not with their
square. Counted, never timed: the interpreter's instructions run in the library's own
code (``sys.monitoring``), the same on every machine for one version of Python. Where
twice the tokens is twice the firings, the work is at most 2.5 times as much."""

import os
import sys
import threading
from types import CodeType
from typing import Any, Callable

import pytest

import petritype
from petritype import Arcs, Filters, Guards, Key, Net, NetOperations, Place, Transition, TransitionStatuses

pytestmark = pytest.mark.counts_calls

LIBRARY = os.path.dirname(os.path.abspath(petritype.__file__)) + os.sep
FEW = 150


def instructions(work: Callable[[], Any]) -> tuple[int, Any]:
    """The instructions of the library's code that ``work`` runs on this thread, and
    what it answers."""
    monitoring = sys.monitoring
    tool = next(each for each in range(6) if monitoring.get_tool(each) is None)
    thread = threading.get_ident()
    count = 0

    def ran(code: CodeType, offset: int) -> Any:
        nonlocal count
        if not code.co_filename.startswith(LIBRARY):
            return monitoring.DISABLE
        if threading.get_ident() == thread:
            count += 1
        return None

    monitoring.use_tool_id(tool, "instructions")
    monitoring.register_callback(tool, monitoring.events.INSTRUCTION, ran)
    monitoring.set_events(tool, monitoring.events.INSTRUCTION)
    try:
        answer = work()
    finally:
        monitoring.set_events(tool, monitoring.events.NO_EVENTS)
        monitoring.register_callback(tool, monitoring.events.INSTRUCTION, None)
        monitoring.free_tool_id(tool)
    return count, answer


def eat(x: int) -> None:
    return None


def eat_each(x: list[int]) -> None:
    return None


def eat_two(x: int, y: int) -> None:
    return None


def eat_two_each(x: list[int], y: list[int]) -> None:
    return None


def lawful(x: int) -> bool:
    return True


def lawful_each(x: list[int]) -> bool:
    return True


def not_the_oldest(x: int) -> bool:
    return x > 0


def stock(name: str, tokens: int) -> Place:
    return Place(name, int, list(range(tokens)), keys={"n": Key(lambda token: token, int)})


def one(transition: Callable[..., Any], *arcs: Any, **more: Any) -> Callable[[int], Net]:
    """``T`` over ``S`` and ``R`` of as many tokens: a batch transition that takes them
    all in one firing, or one of as much auto-concurrency."""
    def built(tokens: int) -> Net:
        given = more if more.get("batch") and "batch_at_most" not in more else {**more, "auto_concurrency": tokens}
        return NetOperations.build([
            stock("S", tokens), stock("R", tokens), Transition("T", transition, inputs=list(arcs), inline=True, **given),
        ])

    return built


X, Y = Arcs.take("x", "S"), Arcs.take("y", "R")
X_EACH, Y_EACH = Arcs.take("x", "S", list_of=1), Arcs.take("y", "R", list_of=1)
PAIR = Guards.same_key(("x", "n"), ("y", "n"))
CASES = {
    "a batch": (one(eat_each, X_EACH, batch=True), 1),
    "a batch, a filter": (
        one(eat_each, Arcs.take("x", "S", list_of=1, filter=Filters.function(lawful)), batch=True), 1,
    ),
    "a batch, a guard": (one(eat_each, X_EACH, batch=True, guard=Guards.function(lawful_each)), 1),
    "a batch, pairs by a key": (one(eat_two_each, X_EACH, Y_EACH, batch=True, guard=PAIR), 1),
    "a degree": (one(eat, X), FEW),
    "a degree, a filter": (one(eat, Arcs.take("x", "S", filter=Filters.function(lawful))), FEW),
    "a degree, a guard": (one(eat, X, guard=Guards.function(lawful)), FEW),
    "a degree, the oldest token never taken": (one(eat, X, guard=Guards.function(not_the_oldest)), FEW - 1),
    "a degree, two arcs on one place": (one(eat_two, X, Arcs.take("y", "S")), FEW // 2),
    "a degree, pairs by a key": (one(eat_two, X, Y, guard=PAIR), FEW),
    "a degree of batches": (one(eat_each, X_EACH, batch=True, batch_at_most=2), FEW // 2),
}


@pytest.mark.parametrize("case", CASES)
def test_twice_the_tokens_is_about_twice_the_work(case):
    build, degree = CASES[case]
    nets = [build(FEW), build(FEW), build(2 * FEW)]
    TransitionStatuses.of_net(nets[0])  # what a first run works out and keeps is not counted
    few, statuses = instructions(lambda: TransitionStatuses.of_net(nets[1]))
    assert statuses["T"].enabling.enabling_degree == degree
    many, _statuses = instructions(lambda: TransitionStatuses.of_net(nets[2]))
    assert many <= 2.5 * few, f"{case}: {few} instructions for {FEW} tokens, {many} for {2 * FEW}"


@pytest.mark.asyncio
@pytest.mark.parametrize("filter", [None, Filters.function(lawful)])
async def test_a_batch_firing_still_takes_every_token_oldest_first(filter):
    handed: list[list[int]] = []

    def note(x: list[int]) -> None:
        handed.append(x)

    net = NetOperations.build([
        Place("S", int, [5, 3, 4]),
        Transition("T", note, inputs=[Arcs.take("x", "S", list_of=1, filter=filter)], inline=True, batch=True),
    ])
    await NetOperations.fire(net)
    assert handed == [[5, 3, 4]]
