"""Working out how many times a batch firing does its transition, and an enabling
degree, sets each firing's tokens aside and searches again. What was set aside, and what
a guard asked of one arc's token alone refused, is not gone through again at each search,
nor is what a survey would read listed at each, so the work grows with the tokens, not
with their square. Counted, never timed: the interpreter's instructions run in the library's own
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
from petritype.core.net_components import EnablingDegrees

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


def the_younger_half(x: int) -> bool:
    return x % 1000 >= 500


def every_second(x: int) -> bool:
    return x % 2 == 1


def the_younger_half_each(x: list[int]) -> bool:
    return the_younger_half(x[0])


def eat_and_look(x: list[int], all: list[int]) -> None:
    return None


def stock(name: str, tokens: int, halves: bool = False) -> Place:
    """Tokens 0 up, or, in ``halves``, the older half below 500 and the younger from there."""
    half = tokens // 2
    values = [*range(half), *range(500, 500 + tokens - half)] if halves else list(range(tokens))
    return Place(name, int, values, keys={"n": Key(lambda token: token, int)})


def one(transition: Callable[..., Any], *arcs: Any, halves: bool = False, **more: Any) -> Callable[[int], Net]:
    """``T`` over ``S`` and ``R`` of as many tokens: a batch transition that takes them
    all in one firing, or one of as much auto-concurrency."""
    def built(tokens: int) -> Net:
        given = more if more.get("batch") and "batch_at_most" not in more else {**more, "auto_concurrency": tokens}
        return NetOperations.build([
            stock("S", tokens, halves), stock("R", tokens), Transition("T", transition, inputs=list(arcs), inline=True, **given),
        ])

    return built


def of_one_key(tokens: int) -> Net:
    """``T`` pairs ``S`` with ``R``, whose tokens all have one key, by it, and a filter refuses
    the older half of ``R``."""
    places = [
        Place(place.name, int, place.tokens, keys={"n": Key(lambda token: 1, int)})
        for place in (stock("S", tokens), stock("R", tokens, halves=True))
    ]
    late = Arcs.take("y", "R", filter=Filters.function(the_younger_half))
    return NetOperations.build([
        *places, Transition("T", eat_two, inputs=[X, late], guard=PAIR, inline=True, auto_concurrency=tokens),
    ])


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
    "a degree, pairs by a key, a filter": (
        one(eat_two, X, Arcs.take("y", "R", filter=Filters.function(lawful)), guard=PAIR), FEW,
    ),
    "a degree, pairs by one key, a filter that refuses the older half": (of_one_key, FEW // 2),
    "a degree, a guard that refuses the older half": (
        one(eat, X, guard=Guards.function(the_younger_half), halves=True), FEW // 2,
    ),
    "a degree, a guard that refuses every second token": (one(eat, X, guard=Guards.function(every_second)), FEW // 2),
    "a batch, a guard that refuses the older half": (
        one(eat_each, X_EACH, batch=True, guard=Guards.function(the_younger_half_each), halves=True), 1,
    ),
    "a batch, a survey of what is left": (one(eat_and_look, X_EACH, Arcs.read("all", "S", list_of="all"), batch=True), 1),
    "a batch, a survey with a filter": (
        one(eat_and_look, X_EACH, Arcs.read("all", "S", list_of="all", filter=Filters.function(lawful)), batch=True), 1,
    ),
    "a batch, a survey of another place": (
        one(eat_and_look, X_EACH, Arcs.read("all", "R", list_of="all"), batch=True), 1,
    ),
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


# --- the same binding as before ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_search_goes_back_for_a_token_though_all_that_is_left_was_refused_before():
    """``z`` takes odd tokens alone. With 1 and 2, then 1 and 4, given to ``x`` and ``y`` the
    guard refuses 4 and 2; with 2 and 1 the 4 left is refused already, and ``y`` leaves 1."""
    handed: list[tuple[int, int, int]] = []

    def note(x: int, y: int, z: int) -> None:
        handed.append((x, y, z))

    def odd(z: int) -> bool:
        return z % 2 == 1

    net = NetOperations.build([Place("S", int, [1, 2, 4]), Transition(
        "T", note, inputs=[Arcs.take(name, "S") for name in "xyz"], inline=True, guard=Guards.function(odd),
    )])
    await NetOperations.fire(net)
    assert handed == [(2, 4, 1)]


@pytest.mark.asyncio
async def test_a_guard_of_two_arcs_is_still_asked_of_a_token_that_a_guard_after_it_refuses():
    asked: list[tuple[int, int]] = []

    def differ(x: int, y: int) -> bool:
        asked.append((x, y))
        return x != 1 or y != 1

    def odd(y: int) -> bool:
        return y % 2 == 1

    def above(y: int) -> bool:
        return y > 0

    net = NetOperations.build([Place("R", int, [1, 2]), Place("S", int, [2, 1]), Transition(
        "T", eat_two, inputs=[Arcs.take("x", "R"), Arcs.take("y", "S")], inline=True,
        guard=Guards.all_of(Guards.function(above), Guards.function(differ), Guards.function(odd)),
    )])
    await NetOperations.fire(net)
    assert asked == [(1, 2), (1, 1), (2, 2), (2, 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize("filter, left", [(None, [[7, 8, 9], [9]]), (Filters.function(not_the_oldest), [[7, 8, 9], [9]]),
                                          (Filters.function(every_second), [[7, 9], [9]])])
async def test_a_survey_reads_what_the_times_of_its_batch_firing_leave(filter, left):
    handed: list[tuple[list[int], list[int]]] = []

    def note(x: list[int], all: list[int]) -> None:
        handed.append((x, all))

    net = NetOperations.build([Place("S", int, [5, 6, 7, 8, 9]), Transition(
        "T", note, inputs=[Arcs.take("x", "S", list_of=1), Arcs.read("all", "S", list_of="all", filter=filter)],
        inline=True, batch=True, batch_at_most=2,
    )], record_events=True)
    for _firing in range(2):
        assert TransitionStatuses.of_net(net)["T"].enabling.enabled
        await NetOperations.fire(net)
    assert handed == [([5, 6], left[0]), ([7, 8], left[1])]


def test_a_survey_that_must_read_two_bounds_the_times():
    net = NetOperations.build([Place("S", int, list(range(6))), Transition(
        "T", eat_and_look, inputs=[Arcs.take("x", "S", list_of=1), Arcs.read("all", "S", list_of="all", at_least=2)],
        inline=True, batch=True,
    )])
    binding, _launchable = EnablingDegrees.oldest(net, net.transitions[0])
    assert binding is not None and binding.times == 4 and list(binding.reads[0].indices) == [4, 5]
