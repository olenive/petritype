"""One function object given to two transitions of a net answers the same question once
in one piece of work (``rules/nets-and-tokens.md`` 14): a guard, a priority function and
a binding function, asked of the same tokens, levels and parameters. The one answer, or
the one failure, stands for every transition that asks; the next piece of work, other
tokens and a change that reaches what it was handed ask again. Each function records
what it is handed, so that each test holds the questions themselves."""

from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, ExecutionMode, ExternalState, Guards, Level, NestedNets, Net,
    NetOperations, Place, Port, Priorities, RunContext, Runner, SubnetPlace, Transition, TransitionStatuses,
)
from petritype.core.net_components import NetParams
from tests.firing_helpers import as_the_program

pytestmark = [pytest.mark.counts_calls, pytest.mark.asyncio]

DOOR = ExternalState(what="the door")
KINDS = ["guard", "priority", "binding"]


class Shared:
    """A function of ``kind`` to give to several transitions, which records what it is
    handed and answers yes, a priority or its oldest token while ``answers`` says so."""

    def __init__(self, kind: str, answers: Callable[[Any], Any] = lambda x: 1) -> None:
        self.kind = kind
        self.answers = answers
        self.asked: list[Any] = []

        def ask(x: int) -> Any:
            self.asked.append(x)
            return self.answers(x)

        def bind(x: Candidates[int]) -> Optional[dict[str, list[int]]]:
            self.asked.append(tuple(x))
            return {"x": list(x)[:1]} if self.answers(x[0]) else None

        self.function = bind if kind == "binding" else ask

    def given(self) -> dict[str, Any]:
        """The arguments of a transition that carries it."""
        if self.kind == "guard":
            return {"guard": Guards.function(self.function)}
        if self.kind == "priority":
            return {"priority": Priorities.function(self.function)}
        return {"binding_function": BindingFunctions.function(self.function)}

    def drained(self) -> list[Any]:
        found, self.asked = self.asked, []
        return found


def eat(x: int) -> None:
    return None


def net_of(shared: Shared, tokens: list[int], *more: Any, **given: Any) -> Net:
    """``T`` and ``U``, each taking one token of ``S``, which both carry ``shared``."""
    return NetOperations.build([
        *more, Place("S", int, tokens),
        *[Transition(name, eat, inputs=[Arcs.take("x", "S")], inline=True, **shared.given(), **given) for name in "TU"],
    ], exposed=True)


def enabled(net: Net) -> list[bool]:
    statuses = TransitionStatuses.of_net(net)
    return [statuses[name].enabling.enabled for name in "TU"]


def first(shared: Shared, tokens: list[int]) -> Any:
    """What ``shared`` is handed of ``tokens`` as a listing asks it: all of them where it
    chooses among them, else the oldest."""
    return tuple(tokens) if shared.kind == "binding" else tokens[0]


# --- one piece of work ----------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
async def test_a_listing_asks_it_once_for_both(kind):
    shared = Shared(kind)
    net = net_of(shared, [1, 2])
    assert enabled(net) == [True, True]
    assert shared.drained() == [first(shared, [1, 2])]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("act", ["fire", "fire by name", "step"])
async def test_a_choice_and_a_step_never_hand_it_the_same_twice(kind, act):
    shared = Shared(kind)
    net = net_of(shared, [1, 2, 3], reads_external_state=DOOR)
    if act == "step":
        assert [firing.transition for firing in await NetOperations.step(net)] == ["T", "U"]
        # As T launches, U is asked of what T left: other tokens.
        assert shared.drained() == [first(shared, [1, 2, 3]), first(shared, [2, 3])]
        return
    await (NetOperations.fire(net) if act == "fire" else NetOperations.fire(net, "U"))
    assert shared.drained() == [first(shared, [1, 2, 3])]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
async def test_a_run_in_either_mode_hands_it_no_token_twice(kind, mode):
    shared = Shared(kind)
    net = net_of(shared, [1, 2, 3])
    await Runner.run(RunContext(net=net, mode=mode))
    assert net.place("S").tokens == []
    assert shared.drained() == [first(shared, [1, 2, 3][at:]) for at in range(3)]


# --- state outside the net ------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["guard", "binding"])
async def test_a_door_that_opens_as_it_is_asked_gives_both_its_one_answer(kind):
    said = iter([False, True, True])
    shared = Shared(kind, lambda x: next(said))
    net = net_of(shared, [1], reads_external_state=DOOR)
    assert enabled(net) == [False, False], "its one no stands for both"
    assert enabled(net) == [True, True], "asked again in the next piece of work"
    assert len(shared.drained()) == 2


async def test_a_priority_that_moves_as_it_is_asked_gives_both_its_one_answer():
    said = iter([1, 5, 9])
    net = net_of(Shared("priority", lambda x: next(said)), [1], reads_external_state=DOOR)
    for expected in (1, 5):
        statuses = TransitionStatuses.of_net(net)
        assert [status.priority for status in statuses.values()] == [expected, expected]
        assert [status.firable for status in statuses.values()] == [True, True]


@pytest.mark.parametrize("kind", ["guard", "binding"])
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
async def test_a_round_of_a_run_after_the_door_opens_asks_again(kind, mode):
    """``First`` opens the door as it fires, and the round after it asks again."""
    opened = [False]

    def open_it(x: int) -> None:
        opened[0] = True

    shared = Shared(kind, lambda x: opened[0])
    net = net_of(
        shared, [1], Place("Go", int, [1]), Transition("First", open_it, inputs=[Arcs.take("x", "Go")], inline=True),
        reads_external_state=DOOR,
    )
    await Runner.run(RunContext(net=net, mode=mode))
    assert net.place("S").tokens == []
    assert len(shared.drained()) == 2, "no in the first round, yes in the second"


# --- a failure ------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
async def test_one_failure_stands_for_both_and_the_next_piece_of_work_asks_once_again(kind):
    broken = [True]
    error = RuntimeError("the scale is broken")

    def scale(x: int) -> int:
        if broken[0]:
            broken[0] = False
            raise error
        return 1

    shared = Shared(kind, scale)
    net = net_of(shared, [1])
    statuses = TransitionStatuses.of_net(net)
    failed = {"guard": "enabling_failed", "priority": "priority_failed", "binding": "binding_failed"}[kind]
    assert [getattr(status, failed) for status in statuses.values()] == [True, True]
    assert shared.drained() == [first(shared, [1])]
    statuses = TransitionStatuses.of_net(net)
    assert [getattr(status, failed) for status in statuses.values()] == [False, False]
    assert [status.enabling.enabled for status in statuses.values()] == [True, True]
    assert shared.drained() == [first(shared, [1])]


@pytest.mark.parametrize("kind", KINDS)
async def test_a_failure_goes_on_as_the_functions_own(kind):
    error = RuntimeError("the scale is broken")

    def scale(x: int) -> int:
        raise error

    shared = Shared(kind, scale)
    net = net_of(shared, [1])
    TransitionStatuses.of_net(net)
    with pytest.raises(RuntimeError) as raised:
        await NetOperations.fire(net, "U")
    assert raised.value is error


# --- what makes another question ------------------------------------------------------------------


async def test_two_functions_that_share_code_are_two():
    asked: list[tuple[str, int]] = []

    def made(name: str) -> Callable[[int], bool]:
        def fits(x: int) -> bool:
            asked.append((name, x))
            return name == "u"
        return fits

    net = NetOperations.build([Place("S", int, [1]), *[
        Transition(name.upper(), eat, inputs=[Arcs.take("x", "S")], inline=True,
                   guard=Guards.function(made(name), name=f"fits_{name}"))
        for name in ("t", "u")
    ]])
    assert enabled(net) == [False, True]
    assert asked == [("t", 1), ("u", 1)]


async def test_one_function_under_two_names_is_one():
    shared = Shared("guard")
    net = NetOperations.build([Place("S", int, [1]), *[
        Transition(name, eat, inputs=[Arcs.take("x", "S")], inline=True, guard=Guards.function(shared.function, name=name))
        for name in ("T", "U")
    ]])
    assert enabled(net) == [True, True] and shared.drained() == [1]


async def test_an_equal_token_of_another_place_is_another_token():
    """The same number rests in two places: two tokens, so two questions."""
    shared = Shared("guard")
    net = NetOperations.build([Place("A", int, [1]), Place("B", int, [1]), *[
        Transition(name, eat, inputs=[Arcs.take("x", place)], inline=True, **shared.given())
        for name, place in (("T", "A"), ("U", "B"))
    ]])
    assert enabled(net) == [True, True] and shared.drained() == [1, 1]


async def test_a_token_of_a_port_with_the_id_of_another_is_another_token():
    """A port's tokens have the ids the net inside gives them, so two places of one net
    may each hold a token 1."""
    shared = Shared("guard")
    inner = NetOperations.build([Place("P", int, [1], port=True)])
    net = NetOperations.build([
        Place("S", int, [1]), SubnetPlace("Inner", inner, stepping="passive"),
        Transition("T", eat, inputs=[Arcs.take("x", "S")], inline=True, **shared.given()),
        Transition("U", eat, inputs=[Arcs.take("x", Port("Inner", "P"))], inline=True, **shared.given()),
    ])
    assert enabled(net) == [True, True] and shared.drained() == [1, 1]


async def test_a_token_and_a_list_of_that_token_are_two_questions():
    asked: list[Any] = []

    def fits(x: Any) -> bool:
        asked.append(x)
        return isinstance(x, list)

    def eat_list(x: list[int]) -> None:
        return None

    net = NetOperations.build([
        Place("S", int, [1]),
        Transition("T", eat, inputs=[Arcs.take("x", "S")], inline=True, guard=Guards.function(fits)),
        Transition("U", eat_list, inputs=[Arcs.take("x", "S", list_of=1)], inline=True, guard=Guards.function(fits)),
    ])
    assert enabled(net) == [False, True] and asked == [1, [1]]


async def test_each_transition_judges_the_one_answer_of_a_binding_function_by_its_own_arcs():
    """``T`` takes one token and ``U`` two, and the function answers one: right for ``T``,
    an error for ``U``, though it is asked once and answers what can be read only once."""
    asked: list[tuple[int, ...]] = []

    def oldest(xs: Candidates[int]) -> dict[str, Any]:
        asked.append(tuple(xs))
        return {"xs": iter(list(xs)[:1])}

    def eat_all(xs: list[int]) -> None:
        return None

    net = NetOperations.build([Place("S", int, [1, 2]), *[
        Transition(name, eat_all, inputs=[Arcs.take("xs", "S", list_of=number)], inline=True,
                   binding_function=BindingFunctions.function(oldest))
        for name, number in (("T", 1), ("V", 1), ("U", 2))
    ]])
    statuses = TransitionStatuses.of_net(net)
    assert [statuses[name].enabling.enabled for name in ("T", "V", "U")] == [True, True, False]
    assert [statuses[name].binding_failed for name in ("T", "V", "U")] == [False, False, True]
    assert asked == [(1, 2)]


async def test_a_binding_function_handed_another_level_is_asked_again():
    asked: list[int] = []

    def until_two(xs: Candidates[int], out: Level) -> Optional[dict[str, list[int]]]:
        asked.append(out.amount)
        return {"xs": list(xs)[:1]} if out.amount < 2 else None

    def count(xs: list[int]) -> int:
        return len(xs)

    net = NetOperations.build([Place("S", int, [1]), Place("A", int), Place("B", int, [7, 8]), *[
        Transition(name, count, inputs=[Arcs.take("xs", "S", list_of="all")], outputs=[Arcs.output("out", place)],
                   inline=True, binding_function=BindingFunctions.function(until_two))
        for name, place in (("T", "A"), ("U", "B"))
    ]])
    assert enabled(net) == [True, False] and asked == [0, 2]


# --- a change that reaches what it was handed, within a step ----------------------------------------


class Eats:
    """``First``'s function: takes its token and makes each of ``changes``, as the call that
    launched it works, before that chooses again."""

    def __init__(self) -> None:
        self.changes: list[Callable[[], Any]] = []

    def __call__(self, x: int) -> None:
        for change in self.changes:
            as_the_program(change)


def as_first_launches(net: Net, change: Callable[[], Any]) -> None:
    first = net.transition_named("First")
    assert first is not None and isinstance(first.function, Eats)
    first.function.changes.append(change)


def go() -> list[Any]:
    return [Place("Go", int, [1]), Transition("First", Eats(), inputs=[Arcs.take("x", "Go")], inline=True)]


async def test_a_parameter_set_within_a_step_asks_again_once():
    asked: list[tuple[int, int]] = []

    def under(x: int, most: int) -> bool:
        asked.append((x, most))
        return x < most

    net = NetOperations.build([*go(), Place("S", int, [5]), *[
        Transition(name, eat, inputs=[Arcs.take("x", "S")], inline=True, guard=Guards.function(under)) for name in "TU"
    ]], params={"most": 9, "other": 0}, exposed=True)
    as_first_launches(net, lambda: NetParams.set(net, "most", 3))
    assert [firing.transition for firing in await NetOperations.step(net)] == ["First"]
    assert asked == [(5, 9), (5, 3)]


async def test_a_net_a_token_carries_that_changes_within_a_step_asks_again_once():
    asked: list[int] = []

    def empty(net: Net) -> bool:
        asked.append(len(net.place("Bays").tokens))
        return asked[-1] == 0

    def look(net: Net) -> None:
        return None

    held = NetOperations.build([Place("Bays", int, port=True)])
    net = NetOperations.build([
        *go(), Place("Nets", Net, [held], nested=True, stepping="passive"), *[
            Transition(name, look, inputs=[Arcs.read("net", "Nets")], inline=True, guard=Guards.function(empty))
            for name in "TU"
        ],
    ], exposed=True)
    as_first_launches(net, lambda: NestedNets.put(held, "Bays", [7]))
    assert [firing.transition for firing in await NetOperations.step(net)] == ["First"]
    assert asked == [0, 1]
