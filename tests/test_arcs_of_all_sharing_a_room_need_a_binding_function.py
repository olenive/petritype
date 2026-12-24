"""Where the default binding is ambiguous a net is refused when it is built
(``binding_function_rules`` 14, 15): two arcs of all left to the default whose
numbers output arcs into one place with a capacity follow, passing their tokens on or
putting as many new ones. How that room is shared between them would not be settled,
so a binding function decides one of them or both. An arc the function decides
counts at its answer, and one arc of all followed by several arcs into one place is
not ambiguous.

Worked example 1 of the rules, with no binding function, is here: ``Merge`` passes
on all of ``A`` and all of ``B``, at least 1 of each, into ``C``, whose capacity is
5."""

import re
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunction, BindingFunctions, Candidates, NetOperations, PassOn, Place, Results, Transition,
)


def merge(a: list[str], b: list[str]) -> Results:
    return Results(from_a=[PassOn(token) for token in a], from_b=[PassOn(token) for token in b])


def merging(binding: Optional[BindingFunction] = None, outputs: Optional[list] = None, capacity: Optional[int] = 5,
            **more: Any):
    return NetOperations.build([
        Place("A", str, ["a1", "a2", "a3"]), Place("B", str, ["b1", "b2", "b3", "b4"]),
        Place("C", str, capacity=capacity), Place("D", str, capacity=5), Place("Z", str, ["z1"]),
        Transition(
            "Merge", more.pop("function", merge), inline=True, binding_function=binding,
            inputs=more.pop("inputs", None) or [
                Arcs.take("a", "A", list_of="all", at_least=1), Arcs.take("b", "B", list_of="all", at_least=1),
            ],
            outputs=outputs if outputs is not None else [
                Arcs.output("from_a", "C", passes_on="a"), Arcs.output("from_b", "C", passes_on="b"),
            ],
        ),
    ])


SETTLE = (
    "declare a binding function that decides them: BindingFunctions.declaration_order() or "
    "BindingFunctions.even_shares(), or BindingFunctions.as_much_as_fits('a') to decide one and leave the other the "
    "rest"
)


class TestRefused:
    def test_two_arcs_of_all_passed_on_into_one_place_with_a_capacity(self):
        with pytest.raises(ValueError, match=re.escape(
            "transition 'Merge' leaves reset arcs 'a' and 'b' to the default, and output arcs into place 'C', which has "
            f"a capacity of 5, follow the numbers of both, so how its room is shared between them is not settled: {SETTLE}"
        )):
            merging()

    def test_new_tokens_as_many_as_an_arc_of_all_share_the_room_the_same_way(self):
        def counted(a: list[str], b: list[str]) -> Results:
            return Results(from_a=[PassOn(token) for token in a], receipts=[f"for {token}" for token in b])

        with pytest.raises(ValueError, match=re.escape(
            "transition 'Merge' leaves reset arcs 'a' and 'b' to the default, and output arcs into place 'C'"
        )):
            merging(function=counted, outputs=[
                Arcs.output("from_a", "C", passes_on="a"), Arcs.output("receipts", "C", count=Arcs.as_many_as("b")),
            ])

    def test_a_binding_function_that_decides_neither(self):
        def third(z: Candidates[str]) -> dict[str, list[str]]:
            return {"z": list(z)}

        def three(a: list[str], b: list[str], z: list[str]) -> Results:
            return merge(a, b)

        with pytest.raises(ValueError, match=re.escape(
            "transition 'Merge' leaves reset arcs 'a' and 'b' to the default, and output arcs into place 'C', which has "
            "a capacity of 5, follow the numbers of both, so how its room is shared between them is not settled: let "
            "its binding function 'third' decide one of them, or both"
        )):
            merging(BindingFunctions.function(third), function=three, inputs=[
                Arcs.take("a", "A", list_of="all", at_least=1), Arcs.take("b", "B", list_of="all", at_least=1),
                Arcs.take("z", "Z", list_of="all"),
            ])


class TestNotRefused:
    @pytest.mark.parametrize("binding", [
        BindingFunctions.declaration_order(), BindingFunctions.even_shares(), BindingFunctions.as_much_as_fits("a"),
        BindingFunctions.declaration_order("b"),
    ], ids=["declaration order", "even shares", "as much as fits", "one of them named"])
    def test_a_binding_function_that_decides_one_of_them_or_both(self, binding):
        merging(binding)

    def test_a_designer_s_that_decides_one_of_them(self):
        def some(a: Candidates[str]) -> dict[str, list[str]]:
            return {"a": list(a)[:1]}

        merging(BindingFunctions.function(some))

    def test_into_two_places(self):
        merging(outputs=[Arcs.output("from_a", "C", passes_on="a"), Arcs.output("from_b", "D", passes_on="b")])

    def test_into_a_place_without_a_capacity(self):
        merging(capacity=None)

    def test_one_arc_of_all_followed_by_two_arcs_into_one_place(self):
        def doubled(a: list[str]) -> Results:
            return Results(from_a=[PassOn(token) for token in a], copies=[f"copy of {token}" for token in a])

        merging(function=doubled, inputs=[Arcs.take("a", "A", list_of="all", at_least=1)], outputs=[
            Arcs.output("from_a", "C", passes_on="a"), Arcs.output("copies", "C", count=Arcs.as_many_as("a")),
        ])
