"""A result that gives a wrong amount along one output arc and a wrong token along another fails
its firing with every reason at once, each arc in its turn, in the order declared
(rules/arcs.md 23)."""

from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Failed, Key, Net, NestedNets, NetOperations, Place, Placement, Placements, QuantitativePlace, Results, Transition,
)

pytestmark = pytest.mark.asyncio

GAS = (
    "output arc 'gas' to place 'Air' declares 0..2 for each firing, and this firing gave 5 along it: to let it put more, "
    "declare a higher at_most (Arcs.output)"
)
SLUDGE = (
    "output arc 'sludge' to place 'Drain' declares 1..3 for each firing, and this firing gave nothing along it: to let it "
    "put less, declare a lower at_least, 0 for nothing (Arcs.output)"
)
TAG = "transition 'Dissolve': output arc 'tag' to 'Tags' declares no number"
UNKNOWN = "the result names 'smoke', which is not an output arc of its transition"


def lab(gives: Any, asked: Optional[list] = None) -> Net:
    """``Dissolve`` puts an amount of gas, one tag, then an amount of sludge, in that order."""
    def size(tag: str) -> int:
        if asked is not None:
            asked.append(tag)
        return len(tag)

    return NetOperations.build([
        Place("Salt", int, [1]), QuantitativePlace("Air", "whole"), Place("Tags", str, keys={"size": Key(size, kind=int)}),
        QuantitativePlace("Drain", "whole"),
        Transition("Dissolve", lambda salt: gives, inputs=[Arcs.take("salt", "Salt")], outputs=[
            Arcs.output("gas", "Air", at_most=2), Arcs.output("tag", "Tags"),
            Arcs.output("sludge", "Drain", at_least=1, at_most=3),
        ], inline=True),
    ], record_events=True)


async def refused(net: Net) -> str:
    firing = await NetOperations.fire(net, "Dissolve")
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed
    failed = net.drain_events()[-1]
    assert isinstance(failed, Failed) and failed.kind == "result"
    assert net.place("Salt").tokens == [1] and net.place("Tags").tokens == []
    assert NestedNets.level(net, "Air").amount == NestedNets.level(net, "Drain").amount == 0
    assert firing.outcome.error is not None
    return str(firing.outcome.error.__cause__)


async def test_a_wrong_amount_and_a_wrong_token_are_told_together_in_the_order_declared():
    said = await refused(lab(Results(gas=5)))
    gas, tag, sludge = said.split("; also, ")
    assert gas == f"transition 'Dissolve': {GAS}"
    assert tag.startswith(TAG) and "this firing produced 0 along it" in tag
    assert sludge == f"transition 'Dissolve': {SLUDGE}"


async def test_a_name_that_is_no_output_arc_is_told_first():
    said = await refused(lab(Results(gas=5, tag=7, smoke=1, sludge=2)))
    unknown, gas, tag = said.split("; also, ")
    assert unknown == f"{UNKNOWN}; its output arcs are 'gas', 'tag', 'sludge'" and gas == f"transition 'Dissolve': {GAS}" and "Tags" in tag


async def test_two_wrong_amounts_alone_name_the_transition_once_as_before():
    said = await refused(lab(Results(gas=5, tag="t")))
    assert said == f"transition 'Dissolve': {GAS}; also, {SLUDGE}"


async def test_a_wrong_token_alone_is_told_as_before_and_the_amounts_put_nothing():
    said = await refused(lab(Results(gas=2, tag=7, sludge=1)))
    assert "also" not in said and "Tags" in said


async def test_a_sound_result_lands_both_and_asks_its_key_once():
    asked: list = []
    net = lab(Results(gas=2, tag="new", sludge=1), asked)
    firing = await NetOperations.fire(net, "Dissolve")
    assert firing is not None and firing.outcome is not None and firing.outcome.landed and asked == ["new"]
    assert (NestedNets.level(net, "Air").amount, net.place("Tags").tokens, NestedNets.level(net, "Drain").amount) == (2, ["new"], 1)


def beside_a_fixed_amount(gives: Any, **declared: Any) -> Net:
    """``Dissolve`` puts one tag, and a fixed amount of gas before it."""
    return NetOperations.build([
        Place("Salt", int, [1]), QuantitativePlace("Air", "whole"), Place("Tags", str), QuantitativePlace("Drain", "whole"),
        Transition("Dissolve", lambda salt: gives, inputs=[Arcs.take("salt", "Salt")], outputs=[
            Arcs.output("gas", "Air", amount=2), Arcs.output("tag", "Tags"),
        ], inline=True, **declared),
    ], record_events=True)


async def test_the_arcs_told_for_a_name_that_is_none_are_every_output_arc_one_of_a_fixed_amount_too():
    said = await refused(beside_a_fixed_amount(Results(tag="t", smoke=1)))
    assert said == f"{UNKNOWN}; its output arcs are 'gas', 'tag'"


async def test_a_placement_is_told_every_output_arc_too():
    pairs = Placements.function(lambda given: Placement(given), name="placed")
    said = await refused(beside_a_fixed_amount([("smoke", 1), ("tag", "t")], placement_function=pairs))
    assert said == (
        "transition 'Dissolve': pair 0 of its placement names 'smoke', which is not an output arc of the transition; its "
        "output arcs are 'gas', 'tag'"
    )


async def test_a_placement_that_names_the_arc_of_a_fixed_amount_is_told_that_it_gives_nothing_along_it():
    pairs = Placements.function(lambda given: Placement(given), name="placed")
    said = await refused(beside_a_fixed_amount([("tag", "t"), ("gas", 1)], placement_function=pairs))
    assert said == (
        "transition 'Dissolve': pair 1 of its placement names output arc 'gas', which puts the fixed amount 2 at place 'Air': "
        "a placement gives no result along it"
    )


async def test_a_placement_tells_a_name_that_is_none_the_arc_of_a_fixed_amount_and_a_token_that_does_not_fit():
    pairs = Placements.function(lambda given: Placement(given), name="placed")
    said = await refused(beside_a_fixed_amount([("tag", 5), ("gas", 1), ("smoke", 1)], placement_function=pairs))
    unknown, gas, tag = said.split("; also, ")
    assert unknown.startswith("transition 'Dissolve': pair 2 of its placement names 'smoke'")
    assert gas.startswith("transition 'Dissolve': pair 1 of its placement names output arc 'gas', which puts the fixed amount 2")
    assert tag.startswith("transition 'Dissolve': pair 0 of its placement gives along output arc 'tag'")
