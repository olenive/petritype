"""A designer's filter is asked once of one token in one piece of work, whatever arcs of
the net carry it (``rules/nets-and-tokens.md`` 14, 15): two arcs of one transition, two
transitions, an inhibitor arc, or a filter joined with others. Its one answer stands for
them all, a failure too, until the next piece of work or a change that reaches the
token. Each function records what it is handed."""

from typing import Any, Callable

import pytest

from petritype import (
    Arcs, ExternalState, Filters, Launched, NestedNets, Net, NetOperations, Place, RunContext, Runner, Transition,
    TransitionStatuses,
)

pytestmark = [pytest.mark.counts_calls]


class Asked:
    """A filter that records each token it is asked of and answers as ``says`` does."""

    def __init__(self, says: Callable[[Any], Any] = lambda token: True) -> None:
        self.says = says
        self.tokens: list[Any] = []

    def __call__(self, token: Any) -> Any:
        self.tokens.append(list(token) if isinstance(token, list) else token)
        return self.says(token)

    def drained(self) -> list[Any]:
        found, self.tokens = self.tokens, []
        return found


def eat(x: int) -> None:
    return None


def eat_two(x: int, y: int) -> None:
    return None


def net_of(tokens: list[int], *inputs: list[Any], **more: Any) -> Net:
    """``S`` with ``tokens``, and a transition ``T0``, ``T1``, ... for each of ``inputs``."""
    return NetOperations.build([Place("S", int, tokens), *[
        Transition(f"T{at}", eat_two if len(arcs) == 2 else eat, inputs=arcs, inline=True, **more)
        for at, arcs in enumerate(inputs)
    ]], exposed=True)


def enabled(net: Net) -> list[bool]:
    return [status.enabling.enabled for status in TransitionStatuses.of_net(net).values()]


# --- one piece of work ----------------------------------------------------------------------------


def one(asked: Asked) -> Any:
    return Arcs.take("x", "S", filter=Filters.function(asked, name="fits"))


def test_two_transitions_ask_it_once():
    asked = Asked(lambda token: token > 1)
    net = net_of([1, 2, 3], [one(asked)], [one(asked)])
    asked.drained()
    assert enabled(net) == [True, True]
    assert asked.drained() == [1, 2], "and the third token, which neither needs, not at all"


def test_a_transition_that_looks_further_asks_of_the_other_tokens_alone():
    asked = Asked()
    net = net_of([1, 2, 3], [one(asked)], [one(asked), Arcs.take("y", "S", filter=Filters.function(asked, name="fits"))])
    asked.drained()
    assert enabled(net) == [True, True]
    assert asked.drained() == [1, 2]


def test_an_inhibitor_arc_and_a_filter_joined_with_another_share_its_answers():
    asked, other = Asked(), Asked()
    fits, small = Filters.function(asked, name="fits"), Filters.function(other, name="small")
    net = NetOperations.build([
        Place("S", int, [1]),
        Transition("T0", eat, inputs=[Arcs.take("x", "S", filter=fits)], inline=True),
        Transition("T1", eat, inputs=[Arcs.take("x", "S", filter=Filters.all_of(small, fits))], inline=True),
        Transition("T2", eat, inputs=[Arcs.take("x", "S"), Arcs.inhibit("none", "S", filter=fits)], inline=True),
    ])
    asked.drained(), other.drained()
    assert enabled(net) == [True, True, False]
    assert (asked.drained(), other.drained()) == ([1], [1])


def test_a_filter_over_all_is_asked_once_of_the_same_tokens():
    asked = Asked(lambda tokens: tokens[:1])

    def look(seen: list[int]) -> None:
        return None

    net = NetOperations.build([Place("S", int, [1, 2]), *[
        Transition(name, look, inputs=[Arcs.read("seen", "S", list_of="all", filter=Filters.over_all(asked, name="first"))],
                   inline=True)
        for name in ("T", "U")
    ]])
    asked.drained()
    assert enabled(net) == [True, True]
    assert asked.drained() == [[1, 2]]


@pytest.mark.parametrize("act", ["fire", "step", "run"])
@pytest.mark.asyncio
async def test_a_choice_a_step_and_a_run_ask_it_once_of_a_token(act):
    """``T0`` and ``T1`` compete for each token: whoever takes it, the filter was asked of
    it once, in the piece of work that came to it."""
    asked = Asked()
    net = net_of([1, 2, 3], [one(asked)], [one(asked)])
    asked.drained()
    if act == "run":
        await Runner.run(RunContext(net=net))
        assert net.place("S").tokens == [] and sorted(asked.drained()) == [1, 2, 3]
        return
    await (NetOperations.fire(net) if act == "fire" else NetOperations.step(net))
    found = asked.drained()
    assert len(found) == len(set(found)) and found[0] == 1


# --- a new piece of work --------------------------------------------------------------------------


def test_one_that_reads_external_state_is_asked_again_in_a_new_piece_of_work_and_once_within_it():
    opened = [True]
    asked = Asked(lambda token: opened[0])
    net = net_of([1], [one(asked)], [one(asked)], reads_external_state=ExternalState(what="the door"))
    asked.drained()
    assert enabled(net) == [True, True] and asked.drained() == [1]
    opened[0] = False
    assert enabled(net) == [False, False] and asked.drained() == [1]


def test_one_whose_answer_changes_as_it_is_asked_gives_every_arc_its_one_answer():
    answers = iter([True, False, False, True])
    asked = Asked(lambda token: next(answers))
    net = net_of([1], [one(asked)], [one(asked)], reads_external_state=ExternalState(what="the door"))
    asked.drained()
    answers = iter([True, False, False, True])
    assert enabled(net) == [True, True]
    assert enabled(net) == [False, False]


def test_a_new_token_is_asked_about_and_those_that_rest_are_asked_once_at_the_most():
    asked = Asked(lambda token: token > 1)
    net = net_of([1], [one(asked)], [one(asked)])
    asked.drained()
    assert enabled(net) == [False, False] and asked.drained() == [1]
    NestedNets.put(net, "S", [2])
    assert enabled(net) == [True, True]
    assert asked.drained() == [1, 2], "the change marked both transitions, and the two share one asking"


# --- a failure ------------------------------------------------------------------------------------


def test_one_that_fails_fails_every_arc_that_needs_its_answer_and_is_not_asked_again():
    def broken(token: int) -> bool:
        raise RuntimeError("the scale is broken")

    asked = Asked(broken)
    net = net_of([1], [one(asked)], [one(asked)])
    for _piece in range(2):
        asked.drained()
        statuses = TransitionStatuses.of_net(net)
        assert [status.enabling_failed for status in statuses.values()] == [True, True]
        assert asked.drained() == [1], "once in each piece of work"


def test_one_that_fails_and_then_answers_enables_both_in_the_next_piece_of_work():
    working = [False]

    def scale(token: int) -> bool:
        if not working[0]:
            raise RuntimeError("the scale is broken")
        return True

    asked = Asked(scale)
    net = net_of([1], [one(asked)], [one(asked)])
    assert enabled(net) == [False, False]
    working[0] = True
    asked.drained()
    assert enabled(net) == [True, True] and asked.drained() == [1]


# --- a change that reaches the token --------------------------------------------------------------


def bay(present: list[int]) -> Net:
    return NetOperations.build([Place("Bays", int, present, port=True), Place("Rest", int, port=True)])


def yard(asked: Asked, *more: Any) -> Net:
    fits = Filters.function(asked, name="empty")
    return NetOperations.build([
        Place("Nets", Net, [bay([])], nested=True, stepping="passive"),
        *more,
        Transition("T", lambda net: None, inputs=[Arcs.read("net", "Nets", filter=fits)], inline=True),
        Transition("U", lambda net: None, inputs=[Arcs.read("net", "Nets", filter=fits)], inline=True),
    ], exposed=True)


def empty(net: Net) -> bool:
    return not net.place("Bays").tokens


def test_a_change_in_the_net_a_token_carries_between_two_pieces_of_work_asks_again_once():
    asked = Asked(empty)
    net = yard(asked)
    asked.drained()
    assert enabled(net) == [True, True] and len(asked.drained()) == 1
    NestedNets.put(net.place("Nets").tokens[0], "Bays", [7])
    assert enabled(net) == [False, False] and len(asked.drained()) == 1


@pytest.mark.asyncio
async def test_a_change_in_the_net_a_token_carries_within_a_step_asks_again():
    """As ``First`` launches, an observer puts into the net the token carries: ``T`` and
    ``U``, which the same step would launch, are asked for again, and the token no longer
    passes their filter."""
    asked = Asked(empty)
    net = yard(asked, Place("Go", int, [1]), Transition("First", eat, inputs=[Arcs.take("x", "Go")], inline=True))

    def fill(event: Any, _path: Any, _net: Net) -> None:
        if isinstance(event, Launched) and event.transition == "First":
            NestedNets.put(net.place("Nets").tokens[0], "Bays", [7])

    NetOperations.observe(net, fill)
    asked.drained()
    fired = await NetOperations.step(net)
    assert [firing.transition for firing in fired] == ["First"]
    assert len(asked.drained()) == 2, "once before the change and once after it"


@pytest.mark.asyncio
async def test_a_token_that_arrives_within_a_step_asks_nothing_again_of_those_that_rest():
    asked = Asked(lambda token: token > 1)
    net = NetOperations.build([
        Place("Go", int, [1]), Place("S", int, [1, 2]),
        Transition("First", eat, inputs=[Arcs.take("x", "Go")], inline=True),
        *[Transition(name, eat, inputs=[one(asked)], inline=True) for name in ("T", "U")],
    ], exposed=True)

    def add(event: Any, _path: Any, _net: Net) -> None:
        if isinstance(event, Launched) and event.transition == "First":
            NestedNets.put(net, "S", [3])

    NetOperations.observe(net, add)
    asked.drained()
    fired = await NetOperations.step(net)
    assert [firing.transition for firing in fired] == ["First", "T", "U"]
    assert asked.drained() == [1, 2, 3]
