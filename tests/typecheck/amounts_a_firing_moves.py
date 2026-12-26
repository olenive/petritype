"""Arcs that move a fixed amount, and the functions that are handed one, checked by pyright beside
``quantitative_places.py``: a guard, a priority function and a transition function that ask for an
``AmountArc``."""

from typing import Optional, assert_type

from petritype import (
    AmountArc, Arcs, Guards, Level, NestedNets, NetOperations, Place, Priorities, QuantitativePlace, Transition,
)


def half_full(water: AmountArc[float]) -> bool:
    assert_type(water.arc_amount, float)
    assert_type(water.level, Level[float])
    assert_type(water.level.capacity, Optional[float])
    return water.level.capacity is not None and water.level.amount >= water.level.capacity / 2


def fullest_first(bottles: AmountArc) -> float:
    assert_type(bottles.arc_amount, int)
    assert_type(bottles.level.available, int)
    return bottles.level.amount


def deal(bottles: AmountArc[int], order: str, water: AmountArc[float]) -> str:
    return f"{order}: {bottles.arc_amount} of {water.arc_amount} l, {water.level.amount} l left"


bar = NetOperations.build([
    QuantitativePlace("Bottles", "whole", 4), QuantitativePlace("Water", "real", 2.0, capacity=2.0),
    QuantitativePlace("Waste", "real"), Place("Orders", str), Place("Served", str),
    Transition(
        "Deal", deal, guard=Guards.function(half_full), priority=Priorities.function(fullest_first),
        inputs=[Arcs.take("bottles", "Bottles", amount=1), Arcs.take("order", "Orders"),
                Arcs.take("water", "Water", amount=0.25)],
        outputs=[Arcs.output("served", "Served"), Arcs.output("waste", "Waste", amount=0.05)],
    ),
])
assert_type(NestedNets.level(bar, "Water").amount, int | float)
assert half_full(AmountArc[float](arc_amount=0.25, level=Level[float](amount=1.0, capacity=2.0)))
assert fullest_first(AmountArc(arc_amount=1, level=Level(amount=3))) == 3

Arcs.take("water", "Water", amount="extent")  # pyright: ignore[reportArgumentType]
Arcs.output("water", "Water", amount=[0.5])  # pyright: ignore[reportArgumentType]
whole: AmountArc[int] = AmountArc[float](  # pyright: ignore[reportAssignmentType]
    arc_amount=0.25, level=Level[float](amount=1.0),
) if bar.exposed else AmountArc(arc_amount=1, level=Level(amount=1))
