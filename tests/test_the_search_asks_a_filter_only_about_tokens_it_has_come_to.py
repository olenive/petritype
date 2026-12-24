"""The search for a binding asks a filter only about tokens it has come to
(``rules/enabling.md`` 3): where an arc finds no token, how far the search goes back is
worked out from what the filters have answered so far, and an earlier arc's filter is
asked further only once the search has come back to that arc. A filter that raises for a
token the search has not come to is no failure of a transition that has a binding.

``T`` has input arcs on one place, ``P``, each with a filter that accepts some tokens and
raises for others, recording each token it is asked of."""

import asyncio
import functools
import inspect
import itertools
import random
from typing import Any, Callable, Optional

import pytest

from petritype import Arcs, Filters, Guards, Key, NetOperations, Place, Transition, TransitionStatuses
from petritype.core.net_components import EnablingDegrees, Net

pytestmark = pytest.mark.counts_calls


class NoAnswer(Exception):
    """A filter raised."""


def net_of(
    tokens: list[int], arcs: dict[str, Callable[..., Any]], asked: list[str], accepts: dict[str, Any], *others: Transition,
    guard: Any = None,
) -> Net:
    """``T`` with ``arcs`` by name, each made by its function given a filter: one that
    records what it is asked in ``asked`` and answers whether ``accepts`` holds the token,
    raising where that is a function which raises; none where the arc has no entry."""

    def filter_of(name: str) -> Optional[Any]:
        if name not in accepts:
            return None

        def accept(token: int) -> bool:
            asked.append(f"{name}({token})")
            return accepts[name](token)

        return Filters.function(accept, name=f"{name} accepts")

    inputs = [arc(name, filter_of(name)) for name, arc in arcs.items()]

    def function(**handed: Any) -> None:
        pass

    # Its arguments are the arcs' names, each a list where the arc hands one.
    types = {arc.name: int if arc.list_of is None else list[int] for arc in inputs}
    function.__signature__ = inspect.Signature([  # type: ignore[attr-defined]
        inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, annotation=each) for name, each in types.items()
    ])
    function.__annotations__ = {**types, "return": None}
    return NetOperations.build([Place("P", int, tokens), Transition("T", function, inputs=inputs, guard=guard), *others])


def one(name: str, filter: Any) -> Any:
    return Arcs.take(name, "P", filter=filter)


def reads(name: str, filter: Any) -> Any:
    return Arcs.read(name, "P", filter=filter)


def two(name: str, filter: Any) -> Any:
    return Arcs.take(name, "P", list_of=2, filter=filter)


def resets(name: str, filter: Any) -> Any:
    return Arcs.take(name, "P", list_of="all", filter=filter, at_least=1)


def surveys(name: str, filter: Any) -> Any:
    return Arcs.read(name, "P", list_of="all", filter=filter, at_least=1)


def raises_above(most: int) -> Callable[[int], bool]:
    def accept(token: int) -> bool:
        if token > most:
            raise NoAnswer(token)
        return True

    return accept


def bound(net: Net) -> Optional[dict[str, list[int]]]:
    """The tokens each arc of ``T`` is given, ``None`` where it is not enabled."""
    binding, _launchable = EnablingDegrees.oldest(net, net.transitions[0])
    if binding is None:
        return None
    return {
        item.arc.name: [item.place.tokens[index] for index in item.indices]
        for item in (*binding.incoming, *binding.reads)
    }


def test_a_filter_that_raises_for_a_token_not_come_to_does_not_hide_a_binding():
    asked: list[str] = []
    net = net_of([1, 2, 3], {"a": one, "b": one, "c": one}, asked, {"a": raises_above(1), "c": lambda token: token < 3})
    status = TransitionStatuses.of(net, "T")
    assert status.enabling.enabled and not status.enabling_failed
    assert asked[:4] == ["a(1)", "c(1)", "c(2)", "c(3)"], "a is asked of 1 alone as the binding is found"
    assert bound(net) == {"a": [1], "b": [3], "c": [2]}


@pytest.mark.parametrize("late", [resets, surveys], ids=["reset", "survey"])
def test_nor_where_the_arc_that_found_too_few_takes_or_reads_all(late):
    """``c`` would have the one token ``b`` leaves it, 3, which it refuses, until ``b``
    takes 3 in place of 2."""
    asked: list[str] = []
    net = net_of([1, 2, 3], {"a": one, "b": one, "c": late}, asked, {"a": raises_above(1), "c": lambda token: token < 3})
    assert bound(net) == {"a": [1], "b": [3], "c": [2]}
    assert "a(2)" not in asked


def test_nor_where_an_arc_reads_what_a_reset_arc_leaves():
    asked: list[str] = []
    net = net_of([1, 2, 3, 4], {"a": one, "b": one, "r": lambda name, f: Arcs.take(name, "P", list_of="all", filter=f),
                                "s": surveys}, asked,
                 {"a": raises_above(1), "r": lambda token: token > 2})
    assert bound(net) == {"a": [1], "b": [3], "r": [4], "s": [2]}
    assert "a(2)" not in asked


def test_nor_where_a_token_in_use_holds_back_an_arc_that_takes_all():
    """A firing reads 3, which ``c`` would take: it waits, until ``b`` reads 3 in place of 2."""
    asked: list[str] = []
    hold = Transition("Hold", lambda held: None, inputs=[Arcs.read("held", "P", filter=Filters.function(lambda x: x == 3, name="3"))],
                      waits_for_launch=True)
    net = net_of([1, 2, 3], {"a": one, "b": reads, "c": resets}, asked, {"a": raises_above(1)}, hold)
    asyncio.run(NetOperations.fire(net, "Hold"))
    assert bound(net) == {"a": [1], "b": [3], "c": [2]}
    assert EnablingDegrees.oldest(net, net.transitions[0])[1], "it can launch"
    assert "a(2)" not in asked


def test_an_arc_paired_with_a_token_that_lacks_the_key_asks_its_filter_nothing():
    asked: list[str] = []

    def even(token: int) -> bool:
        asked.append(f"b({token})")
        return token % 2 == 0

    net = NetOperations.build([
        Place("P", int, [1, 2], keys={"size": Key(lambda token: None, kind=int, optional=True)}),
        Transition("T", lambda a, b: None, guard=Guards.same_key(("a", "size"), ("b", "size")),
                   inputs=[Arcs.take("a", "P"), Arcs.take("b", "P", filter=Filters.function(even))]),
    ])
    assert bound(net) is None and asked == []


def test_a_filter_that_raises_for_a_token_the_search_comes_back_for_is_told():
    """Nothing but another token of ``a`` could give ``c`` one."""
    asked: list[str] = []
    net = net_of([1, 2], {"a": one, "c": one}, asked, {"a": raises_above(1), "c": lambda token: token == 1})
    assert TransitionStatuses.of(net, "T").enabling_failed
    with pytest.raises(NoAnswer):
        bound(net)
    assert asked == ["a(1)", "c(1)", "c(2)", "a(2)", "a(2)"], "a(2) again, alone, in the next reading"


def test_an_arc_whose_every_other_token_would_leave_no_more_is_asked_no_further_than_that_takes():
    """``a`` and ``b`` accept what ``c`` accepts and no more, so once their filters have
    said so of every token, no other choice is tried: each filter is asked of each token
    once, and the guard-free search is over."""
    asked: list[str] = []
    small = {name: (lambda token: token < 3) for name in "abc"}
    net = net_of([1, 2, 3, 4], {"a": one, "b": one, "c": one}, asked, small)
    assert bound(net) is None
    assert sorted(asked) == sorted(f"{name}({token})" for name in "abc" for token in (1, 2, 3, 4))


def test_an_arc_that_could_leave_no_more_tries_no_other_choice_so_no_guard_is_asked_of_one():
    """``a`` could take 2 in place of 1, which ``c`` could use as well: that would leave
    ``c`` no more, so the guard is not asked of 2 and 1."""
    asked: list[str] = []

    def apart(a: int, b: int) -> bool:
        asked.append(f"guard({a}, {b})")
        return True

    small = {name: (lambda token: token < 3) for name in "abc"}
    net = net_of([1, 2, 3], {"a": one, "b": one, "c": one}, asked, small, guard=Guards.function(apart))
    assert bound(net) is None
    assert [each for each in asked if each.startswith("guard")] == ["guard(1, 2)"]


# --- an arc that takes or reads all, which another choice before it could leave otherwise ------


def test_the_search_goes_back_to_an_arc_that_could_take_one_of_a_refused_list():
    """The guard refuses each list but ``[3]``, which ``c`` has once ``a`` takes 2; ``b``,
    which may take 3, is gone back to first."""
    asked: list[str] = []
    arcs = {"a": one, "b": one, "c": resets}
    accepts = {"a": lambda token: token in (1, 2), "b": lambda token: token in (5, 3), "c": lambda token: token in (2, 3)}

    def wanted(c: list[int]) -> bool:
        return c == [3]

    net = net_of([1, 5, 2, 3], arcs, asked, accepts, guard=Guards.function(wanted))
    assert bound(net) == {"a": [2], "b": [5], "c": [3]}


@pytest.mark.parametrize("in_use", [False, True], ids=["none of the list", "one of the list, in use"])
def test_and_to_none_that_could_not(in_use):
    """``a`` could take 4, which ``c`` does not, and, where it accepts 3 too, not that:
    a firing reads it. So ``a`` tries no other choice, and its guard is asked of 1 alone."""
    asked: list[str] = []

    def lone(a: int) -> bool:
        asked.append(f"guard({a})")
        return True

    guard = Guards.function(lone)
    if not in_use:
        guard = Guards.all_of(guard, Guards.function(never))
    accepts = {"a": lambda token: token in ((1, 4, 3) if in_use else (1, 4)), "c": lambda token: token in (2, 3)}
    hold = Transition("Hold", lambda held: None, inputs=[Arcs.read("held", "P", filter=Filters.function(lambda x: x == 3, name="3"))],
                      waits_for_launch=True)
    net = net_of([1, 4, 2, 3], {"a": one, "c": resets}, asked, accepts, hold, guard=guard)
    if in_use:
        asyncio.run(NetOperations.fire(net, "Hold"))
        asked.clear()
        assert not EnablingDegrees.oldest(net, net.transitions[0])[1]
    else:
        assert bound(net) is None
    assert [each for each in asked if each.startswith("guard")][:1] == ["guard(1)"] and "guard(4)" not in asked


def never(c: list[int]) -> bool:
    return False


def test_going_back_takes_no_more_choices_for_what_it_has_not_asked():
    """Twelve arcs that accept the same eleven tokens have no binding, which is known from
    what their filters answer: were each arc not asked of every token taken to blame, the
    search would go through the orders of the eleven, forty million of them."""
    asked: list[str] = []
    names = [f"a{number}" for number in range(12)]
    net = net_of(list(range(20)), {name: one for name in names}, asked, {name: (lambda token: token < 11) for name in names})
    assert bound(net) is None
    assert len(asked) <= 12 * 20 and len(set(asked)) == len(asked)


# --- against a plain reckoning ----------------------------------------------------------------


KINDS = {"one": (one, 1), "reads": (reads, 1), "two": (two, 2), "resets": (resets, "all"), "surveys": (surveys, "all")}


def reckoned(
    tokens: list[int], arcs: list[tuple[str, str]], answers: dict[str, dict[int, Optional[bool]]], asked: set[str],
) -> Optional[dict[str, list[int]]]:
    """The binding found one step at a time: the arcs of a number in the order declared,
    then a reset arc, then a survey arc; each tries its sets of tokens, oldest first, of
    those its filter accepts that no arc before it took, asking its filter of the next
    token of the place only as it comes to it; where one finds none, the arc before it
    tries its next. ``answers`` has ``None`` where a filter raises."""
    order = sorted(arcs, key=lambda arc: {"resets": 1, "surveys": 2}.get(arc[1], 0))

    def accepted(name: str) -> Any:
        for token in tokens:
            if name in answers:
                asked.add(f"{name}({token})")
                if answers[name][token] is None:
                    raise NoAnswer(token)
                if not answers[name][token]:
                    continue
            yield token

    def sets(name: str, kind: str, taken: set[int]) -> Any:
        free = (token for token in accepted(name) if token not in taken)
        if KINDS[kind][1] == 1:
            return ([token] for token in free)
        if KINDS[kind][1] == 2:
            return (list(pair) for pair in lazily_paired(free))
        every = list(free)
        return iter([every] if every else [])

    def descend(at: int, chosen: dict[str, list[int]]) -> Optional[dict[str, list[int]]]:
        if at == len(order):
            return chosen
        name, kind = order[at]
        for candidate in sets(name, kind, set(itertools.chain(*chosen.values()))):
            found = descend(at + 1, {**chosen, name: candidate})
            if found is not None:
                return found
        return None

    return descend(0, {})


def lazily_paired(free: Any) -> Any:
    """The pairs of ``free`` in order of age, each listed only as it is come to."""
    listed: list[int] = []

    def has(position: int) -> bool:
        while len(listed) <= position:
            token = next(free, None)
            if token is None:
                return False
            listed.append(token)
        return True

    first = 0
    while has(first + 1):
        second = first + 1
        while has(second):
            yield (listed[first], listed[second])
            second += 1
        first += 1


def answered(answers: dict[int, Optional[bool]], token: int) -> bool:
    answer = answers[token]
    if answer is None:
        raise NoAnswer(token)
    return answer


@pytest.mark.parametrize("block", range(20))
def test_the_search_finds_what_a_step_back_at_a_time_finds_and_asks_no_more(block):
    """Two hundred nets a block, their arcs, filters and what the filters raise for
    drawn by a fixed seed."""
    chance = random.Random(block)
    found_beside_a_failure = 0
    for _net in range(200):
        tokens = list(range(1, chance.randint(2, 6) + 1))
        kinds = [chance.choice(["one", "one", "reads", "two"]) for _arc in range(chance.randint(2, 4))]
        kinds += [kind for kind in ("resets", "surveys") if chance.random() < 0.3]
        arcs = [(f"arc{number}", kind) for number, kind in enumerate(kinds)]
        fails = chance.choice([0.0, 0.1, 0.25])
        answers: dict[str, dict[int, Optional[bool]]] = {
            name: {token: None if chance.random() < fails else chance.random() < 0.6 for token in tokens}
            for name, _kind in arcs if chance.random() < 0.8
        }

        asked: list[str] = []
        net = net_of(
            tokens, {name: KINDS[kind][0] for name, kind in arcs}, asked,
            {name: functools.partial(answered, each) for name, each in answers.items()},
        )
        plainly: set[str] = set()
        try:
            expected = reckoned(tokens, arcs, answers, plainly)
        except NoAnswer:
            try:
                bound(net)  # it may go back further at once, and so past the failure
            except NoAnswer:
                pass
            continue
        assert bound(net) == expected, (arcs, answers)
        assert set(asked) <= plainly and len(set(asked)) == len(asked), (arcs, answers, sorted(set(asked) - plainly))
        if expected is not None and any(None in each.values() for each in answers.values()):
            found_beside_a_failure += 1
    assert found_beside_a_failure > 0
