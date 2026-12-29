"""Arcs that move, read or survey an amount, and the functions that are handed one, checked by
pyright beside ``quantitative_places.py``: a guard, a priority function and a transition function
that ask for an ``AmountArc``; a transition function that gives an amount, by its arc's name; and a
transition with no transition function."""

from typing import Any, Callable, Optional, assert_type

from petritype import (
    AmountArc, Arcs, Guards, Level, NestedNets, NetOperations, Parameter, Place, Priorities, QuantitativePlace, Results, Transition,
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

Arcs.output("water", "Water", amount=[0.5])  # pyright: ignore[reportArgumentType]
whole: AmountArc[int] = AmountArc[float](  # pyright: ignore[reportAssignmentType]
    arc_amount=0.25, level=Level[float](amount=1.0),
) if bar.exposed else AmountArc(arc_amount=1, level=Level(amount=1))


def enough_left(heat: AmountArc[float], rest: AmountArc[float]) -> bool:
    assert_type(rest.arc_amount, float)
    return rest.arc_amount >= heat.arc_amount and rest.level.reading is None


def taste(heat: AmountArc[float], rest: AmountArc[float], glasses: AmountArc) -> str:
    assert_type(heat.level.reading, Optional[float])
    assert_type(glasses.arc_amount, int)
    return f"{heat.arc_amount} read, {rest.arc_amount} beside it"


NetOperations.build([
    QuantitativePlace("Water", "real", 2.0), QuantitativePlace("Glasses", "whole", 4), Place("Notes", str),
    Transition(
        "Taste", taste, guard=Guards.function(enough_left),
        inputs=[Arcs.read("heat", "Water", amount=0.5), Arcs.read("rest", "Water", amount="all", at_least=0.25),
                Arcs.read("glasses", "Glasses", amount="all"), Arcs.inhibit("full", "Water", amount=2.5),
                Arcs.inhibit("many", "Glasses")],
        outputs=[Arcs.output("note", "Notes")],
    ),
]) if bar.exposed else None



def dissolve(heat: AmountArc[float]) -> Results:
    room = heat.level.room
    assert_type(room, Optional[float])
    return Results(dissolved=min(heat.arc_amount, 0.5 if room is None else room), note="done")


def answers_by_type(heat: AmountArc[float]) -> float:
    return heat.arc_amount


split = Transition(
    "Split", dissolve, inputs=[Arcs.take("heat", "Water", amount=0.5)],
    outputs=[Arcs.output("dissolved", "Waste", at_least=0.0, at_most=0.5), Arcs.output("note", "Notes")],
)
drain = Transition("Drain", None, inputs=[Arcs.take("water", "Water", amount=0.5)], waits_for_launch=True)
assert_type(drain.function, Optional[Callable[..., Any]])
Arcs.output("dissolved", "Waste", at_most="any")
Arcs.output("dissolved", "Waste", at_least=1, at_most=2.5)
Arcs.output("dissolved", "Waste", at_most=Parameter("load"), recheck_limits_when_landing=True)
Arcs.output("dissolved", "Waste", at_most="extent")  # pyright: ignore[reportArgumentType]
Arcs.output("dissolved", "Waste", at_least="any")  # pyright: ignore[reportArgumentType]
# What a function returns is judged as the net is built, not by the type checker.
Transition("Split", answers_by_type, outputs=[Arcs.output("dissolved", "Waste", at_most=0.5)])
Transition("Drain")  # pyright: ignore[reportCallIssue]

Arcs.inhibit("full", "Water", amount="all")  # pyright: ignore[reportArgumentType]
