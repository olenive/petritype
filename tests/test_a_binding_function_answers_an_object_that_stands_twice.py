"""A binding function's answer is judged by how often it gives an object, not by which
of its tokens the object is: two tokens that are one object, as two equal small
numbers are, stand twice, and each time the answer gives it, along any arc it decides,
is the oldest of them no arc was given yet. Given more often than it stands, it is one
token twice or one token for two arcs."""

import asyncio
from typing import Callable

import pytest

from petritype import Arcs, BindingFunctions, Candidates, Net, NetOperations, Place, Transition


def two(a: list[int], b: list[int]) -> None:
    raise AssertionError("never launched")


def stock(tokens: list[int], answer: Callable[..., dict[str, list[int]]], a: int = 1, b: int = 1) -> Net:
    return NetOperations.build([
        Place("S", int, tokens),
        Transition(
            "T", two, inputs=[Arcs.take("a", "S", list_of=a), Arcs.take("b", "S", list_of=b)], outputs=[],
            waits_for_launch=True, binding_function=BindingFunctions.function(answer),
        ),
    ])


def taken(net: Net) -> dict[str, list[int]]:
    """The positions in ``S`` of the tokens each arc of the firing takes."""
    ids = list(net.place("S").token_ids)
    asyncio.run(NetOperations.fire(net, "T"))
    (firing,) = NetOperations.firings_reserved(net)
    found: dict[str, list[int]] = {}
    for token in firing.tokens:
        found.setdefault(token.arc, []).append(ids.index(token.id))
    return found


def split(a: Candidates[int], b: Candidates[int]) -> dict[str, list[int]]:
    return {"a": [a[0]], "b": [b[1]]}


def split_the_other_way(a: Candidates[int], b: Candidates[int]) -> dict[str, list[int]]:
    return {"a": [a[1]], "b": [b[0]]}


@pytest.mark.parametrize("answer", [split, split_the_other_way])
def test_two_tokens_that_are_one_object_go_to_two_arcs(answer):
    """No answer can tell the two apart, so the first arc declared takes the older."""
    assert taken(stock([1, 1], answer)) == {"a": [0], "b": [1]}


def test_two_equal_tokens_that_are_two_objects_go_as_they_were_given():
    a, b = (int("1000") for _ in range(2))
    assert a is not b
    assert taken(stock([a, b], split_the_other_way)) == {"a": [1], "b": [0]}


def test_three_tokens_that_are_one_object_are_shared_between_two_arcs():
    def shared(a: Candidates[int], b: Candidates[int]) -> dict[str, list[int]]:
        return {"b": [b[0]], "a": [a[1], a[2]]}

    assert taken(stock([1, 1, 1], shared, a=2)) == {"a": [0, 1], "b": [2]}


def test_a_token_that_stands_beside_them_is_itself():
    def around(a: Candidates[int], b: Candidates[int]) -> dict[str, list[int]]:
        return {"a": [a[2], a[1]], "b": [b[0]]}

    assert taken(stock([1, 7, 1], around, a=2)) == {"a": [0, 1], "b": [2]}


@pytest.mark.parametrize("tokens", [[1, 2], [1, 1, 2]])
def test_an_object_given_more_often_than_it_stands_is_an_error(tokens):
    ones = tokens.count(1)

    def twice(a: Candidates[int], b: Candidates[int]) -> dict[str, list[int]]:
        return {"a": [1] * (ones + 1), "b": [2]}

    def along_two(a: Candidates[int], b: Candidates[int]) -> dict[str, list[int]]:
        return {"a": [1] * ones, "b": [1]}

    with pytest.raises(ValueError, match="a token it was not handed for that arc, or one token twice"):
        taken(stock(tokens, twice, a=ones))
    with pytest.raises(ValueError, match="answered one token for two arcs on place 'S'"):
        taken(stock(tokens, along_two, a=ones))
