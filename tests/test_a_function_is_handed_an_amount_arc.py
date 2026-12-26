"""A guard, a priority function and the transition function that name an arc on a quantitative
place are each handed one ``AmountArc``: the arc's amount, and the level of its place as the
transition's own arcs there leave it."""

import datetime
from typing import Any

import pytest
from pydantic import ValidationError

from petritype import (
    AmountArc, Arcs, Clock, Guards, Level, Net, NestedNets, NetOperations, Place, Priorities, QuantitativePlace, Timings,
    Transition, TransitionStatuses,
)

pytestmark = pytest.mark.asyncio


def nothing(**_: Any) -> None:
    return None


def pouring(asked: list, kind: Any = "real", **declared: Any) -> Net:
    """Pour takes 2 from Vat, which holds 7 of 10 and keeps 1, and puts 3 back."""
    def pour(syrup: Any) -> None:
        asked.append(("function", syrup))

    def guard(syrup: Any) -> bool:
        asked.append(("guard", syrup))
        return True

    def priority(syrup: Any) -> float:
        asked.append(("priority", syrup))
        return syrup.level.amount

    return NetOperations.build([
        QuantitativePlace("Vat", kind, 7, minimum=1, capacity=10),
        Transition("Pour", pour, inline=True, guard=Guards.function(guard), priority=Priorities.function(priority), **declared,
                   inputs=[Arcs.take("syrup", "Vat", amount=2)], outputs=[Arcs.output("back", "Vat", amount=3)]),
    ], exposed=True, clock=Clock.simulated(datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc), rate=0))


@pytest.mark.parametrize("kind", ["whole", "real"])
async def test_each_is_handed_the_same_with_its_own_arcs_counted(kind):
    asked: list = []
    net = pouring(asked, kind)
    await NetOperations.fire(net, "Pour")
    if kind == "whole":
        shape = AmountArc(arc_amount=2, level=Level(amount=5, coming=1, minimum=1, capacity=10))
    else:
        shape = AmountArc[float](arc_amount=2.0, level=Level[float](amount=5.0, coming=1.0, minimum=1.0, capacity=10.0))
    assert asked == [("guard", shape), ("priority", shape), ("function", shape)], "each asked once"
    assert all(type(handed) is type(shape) for _who, handed in asked)
    assert (shape.level.available, shape.level.room) == (4, 4)
    assert NestedNets.level(net, "Vat").amount == 8


async def test_each_further_firing_of_the_enabling_degree_is_judged_with_the_earlier_ones_out():
    asked: list = []
    net = pouring(asked, "whole", auto_concurrency=9)
    assert TransitionStatuses.of(net, "Pour").enabling.enabling_degree == 3
    levels = [(handed.level.amount, handed.level.out, handed.level.coming) for who, handed in asked if who == "guard"]
    assert levels == [(5, 0, 1), (3, 2, 2), (1, 4, 3)]


@pytest.mark.counts_calls
async def test_a_guard_is_asked_again_once_a_figure_of_its_level_has_changed_and_not_before():
    asked: list = []
    net = pouring(asked, "whole")
    for _ in range(2):
        assert TransitionStatuses.of(net, "Pour").enabling.enabled
    assert len(asked) == 2, "the guard and the priority, once each"
    NestedNets.add_amount(net, "Vat", 1)
    assert TransitionStatuses.of(net, "Pour").enabling.enabled
    assert [handed.level.amount for _who, handed in asked] == [5, 5, 6, 6]


async def test_a_guard_by_the_level_lets_an_amount_move_only_while_the_place_is_half_full():
    def half_full(water: AmountArc[float]) -> bool:
        assert water.level.capacity is not None
        return water.level.amount >= water.level.capacity / 2

    net = NetOperations.build([
        QuantitativePlace("Tank", "real", 4.0, capacity=4.0),
        Transition("Drain", nothing, inline=True, auto_concurrency=9, guard=Guards.function(half_full),
                   inputs=[Arcs.take("water", "Tank", amount=0.75)]),
    ])
    assert TransitionStatuses.of(net, "Drain").enabling.enabling_degree == 2
    while await NetOperations.step(net):
        pass
    assert NestedNets.level(net, "Tank").amount == 2.5


async def test_a_guard_of_a_token_and_a_level_forgets_a_refusal_as_the_level_changes():
    """A token refused at one level is offered again at the next, within one enabling degree."""
    def deep_enough(order: int, water: AmountArc) -> bool:
        return order >= water.level.amount

    net = NetOperations.build([
        Place("Orders", int, [1, 2, 3]), QuantitativePlace("Tank", "whole", 4),
        Transition("Fill", nothing, inline=True, guard=Guards.function(deep_enough), auto_concurrency=9,
                   inputs=[Arcs.take("order", "Orders"), Arcs.take("water", "Tank", amount=1)]),
    ])
    assert TransitionStatuses.of(net, "Fill").enabling.enabling_degree == 3, "3 at 3 left, 2 at 2 left, 1 at 1 left"
    await NetOperations.fire(net, "Fill")
    assert list(net.place("Orders").tokens) == [1, 2]


async def test_every_try_is_handed_the_level_of_the_first_moment():
    handed: list = []

    def pour(syrup: AmountArc) -> None:
        handed.append(syrup)
        if len(handed) < 2:
            raise RuntimeError("the pump is blocked")

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 7),
        Transition("Pour", pour, inline=True, tries=2, wait_between_tries=Timings.after(datetime.timedelta(seconds=1)),
                   inputs=[Arcs.take("syrup", "Vat", amount=2)]),
    ], exposed=True, clock=Clock.simulated(datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc), rate=0))
    await NetOperations.fire(net, "Pour")
    NestedNets.add_amount(net, "Vat", 50)
    NetOperations.advance(net)
    await NetOperations.catch_up(net)
    assert handed == [AmountArc(arc_amount=2, level=Level(amount=5))] * 2


async def test_a_reservation_s_function_is_handed_the_level_of_the_reservation():
    handed: list = []
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 7),
        Transition("Pour", lambda syrup: handed.append(syrup), inline=True, waits_for_launch=True,
                   inputs=[Arcs.take("syrup", "Vat", amount=2)]),
    ], exposed=True)
    await NetOperations.fire(net, "Pour")
    NestedNets.add_amount(net, "Vat", 50)
    await NetOperations.launch(net, "Pour")
    assert [each.level.amount for each in handed] == [5]


async def test_two_transitions_that_share_a_function_are_each_answered_for_their_own_amount():
    """A function is asked once for the same question, and another level is another question."""
    asked: list = []

    def fullest(water: AmountArc) -> float:
        asked.append(water)
        return water.level.amount

    def deep(water: AmountArc) -> bool:
        return water.level.amount >= 5

    net = NetOperations.build([
        *(QuantitativePlace(name, "whole", number) for name, number in (("A", 3), ("B", 9), ("C", 9))),
        *(Transition(f"Drain {name}", nothing, inline=True, priority=Priorities.function(fullest),
                     inputs=[Arcs.take("water", name, amount=1)]) for name in ("A", "B", "C")),
        *(Transition(f"Tap {name}", nothing, inline=True, guard=Guards.function(deep),
                     inputs=[Arcs.take("water", name, amount=1)]) for name in ("A", "B")),
    ])
    statuses = TransitionStatuses.of_net(net)
    assert [statuses[f"Drain {name}"].priority for name in ("A", "B", "C")] == [2, 8, 8]
    assert [statuses[f"Tap {name}"].enabling.enabled for name in ("A", "B")] == [False, True]
    assert len(asked) == 2, "B and C are the same question"


async def test_a_function_that_takes_any_keyword_is_handed_only_what_it_names():
    handed: list = []

    def pour(**named: Any) -> None:
        handed.append(named)

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 7), Transition("Pour", pour, inline=True, inputs=[Arcs.take("syrup", "Vat", amount=2)]),
    ])
    await NetOperations.fire(net, "Pour")
    assert handed == [{}]


async def test_one_made_by_hand_agrees_with_its_kind_and_every_reason_is_told():
    made = AmountArc[float](arc_amount=0.5, level=Level[float](amount=1.5))
    assert repr(made).startswith("AmountArc[float](arc_amount=0.5, level=Level[float](amount=1.5,")
    assert AmountArc[int] is AmountArc
    with pytest.raises(ValidationError):
        made.arc_amount = 1.0  # type: ignore[misc]
    for make, words in (
        (lambda: AmountArc[float](arc_amount=1, level=Level(amount=1)),
         "an AmountArc[float] says that the arc's amount is 1, an int, not a real, which is a float; also, an "
         "AmountArc[float] is given a Level[int]: its level is a Level[float]"),
        (lambda: AmountArc(arc_amount=1.5, level=Level[float](amount=1.5)),
         "an AmountArc[int] says that the arc's amount is 1.5, a float, not a whole number, which is an int; also, an "
         "AmountArc[int] is given a Level[float]: its level is a Level[int]"),
    ):
        with pytest.raises(ValidationError) as refused:
            make()
        assert words in str(refused.value)
    with pytest.raises(TypeError, match=r"there is no AmountArc\[str\]"):
        AmountArc[str]  # type: ignore[type-var]
