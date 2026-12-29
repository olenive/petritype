"""A figure of a real place is right where a step of its reckoning passes the range of a real
number: the same steps are made on halves of the numbers and the result doubled, so that only
the figure is cut to the range. So of the level, of what a set comes to, of what a save writes,
and of what a refusal and a function are told. Whole numbers are exact, whatever their size on
the way."""

import asyncio
import math
import random
import sys
from fractions import Fraction
from typing import Any, Optional

import pytest

from petritype import (
    AmountArc, Arcs, BindingFunctions, Level, NestedNets, Net, NetOperations, PlaceFullError, QuantitativePlace, Results,
    Transition,
)
from petritype.core.quantities import (
    BatchAmounts, BatchAmountsAt, NamedAmountAt, NamedAmounts, QuantityHold, QuantityHolds, QuantityJudging,
    QuantityLevels, QuantityLimits, QuantityNumbers, QuantityStanding, QuantityWrites,
)

END, TOP, BOTTOM = sys.float_info.max, 2**63 - 1, -(2**63)
of = QuantityHolds.of_firing


def limits(kind: Any, minimum: Any, capacity: Any = None, **tolerances: Any) -> QuantityLimits:
    return QuantityLimits(kind=kind, minimum=minimum, capacity=capacity, **tolerances)


def before_a_set(*holds: QuantityHold) -> tuple[QuantityHold, ...]:
    return QuantityHolds.as_a_set_leaves(holds)


def cut(kind: str, exact: Fraction) -> Any:
    """``exact`` within the range, as the nearest number of ``kind``."""
    low, high = (BOTTOM, TOP) if kind == "whole" else (-END, END)
    within = min(max(exact, Fraction(low)), Fraction(high))
    return int(within) if kind == "whole" else float(within)


def exactly(place: QuantityLimits, number: Any, holds: Any) -> dict[str, Any]:
    """The figures of the level by exact arithmetic, each cut at its end alone."""
    zero = Fraction(0)
    out, coming = (sum((Fraction(getattr(hold, name)) for hold in holds), zero) for name in ("take", "coming"))
    amount = Fraction(number) - sum((Fraction(hold.take) for hold in holds if not hold.before_set), zero)
    room = Fraction(QuantityLevels.top(place)) - amount - out - coming
    figures = {
        "amount": amount, "available": max(amount - Fraction(place.minimum), zero), "room": max(room, zero), "out": out,
        "coming": coming,
    }
    return {name: cut(place.kind, figure) for name, figure in figures.items()}


def told(standing: QuantityStanding) -> dict[str, Any]:
    level = QuantityLevels.level(standing)
    return {
        "amount": level.amount, "available": level.available, "room": QuantityLevels.room(standing), "out": level.out,
        "coming": level.coming,
    }


# --- the figures of a level ---


@pytest.mark.parametrize("place, number, holds, figure, right", [
    pytest.param(limits("real", -1e300, END), -5e299, [of("real", put=5e307)], "room", 1.2976931398623158e308,
                 id="room, one firing under way"),
    pytest.param(limits("real", -1e308, 1e308), -1e308, [of("real", put=9e307)], "room", 1.1e308, id="room, a capacity"),
    pytest.param(limits("real", -END, END), END, [of("real", 1e308)] * 2, "amount", -2.023068651376843e307, id="amount"),
    pytest.param(limits("real", -END, END), END, [of("real", 1e308)] * 2, "available", 1.595386269724631e308,
                 id="available"),
    pytest.param(limits("real", -END, END), 0.0, [*before_a_set(of("real", 1e308)), of("real", 1e308)], "room",
                 7.976931348623157e307, id="room, what is out is past the range"),
    pytest.param(limits("real", -END, END), -1e308, before_a_set(*[of("real", 1e308)] * 2), "room", 7.976931348623157e307,
                 id="room, all that is out was taken before a set"),
    pytest.param(limits("real", -END, END), -END, [of("real", put=9e307)] * 2, "coming", END, id="coming, cut at its end"),
    pytest.param(limits("real", -END, END), -END, [of("real", put=9.5e307)] * 2, "room", 1.6953862697246314e308,
                 id="room, what is coming is past the range"),
])
def test_a_figure_is_cut_only_at_its_end(place, number, holds, figure, right):
    figures = told(QuantityLevels.standing(place, number, holds))
    assert figures[figure] == pytest.approx(right, rel=1e-14, abs=0)
    assert figures == pytest.approx(exactly(place, number, holds), rel=1e-14, abs=0)


def test_what_is_available_beside_a_read_is_reckoned_from_the_amount_that_is_there():
    place = limits("real", -END, END)
    level = QuantityLevels.level(QuantityLevels.standing(place, END, [
        *before_a_set(of("real", 1e308)), of("real", 1e308, read=1e307),
    ]))
    assert (level.amount, level.reading, level.available) == (END - 1e308, 1e307, END - 1e308 - 1e307)
    past = QuantityLevels.level(QuantityLevels.standing(place, END, [of("real", 9e307)] * 2))
    assert past.available == pytest.approx(1.795386269724631e308, rel=1e-14)


def test_the_level_that_a_transitions_own_arcs_leave_is_reckoned_so_too():
    """What its binding function is told: its take gone and its put coming."""
    place = limits("real", -END, END)
    held = [of("real", 9e307)]
    left = QuantityLevels.as_own_arcs_leave(QuantityLevels.standing(place, 0.0, held), take=8e307, put=1.7e308)
    assert told(left) == pytest.approx({
        "amount": -1.7e308, "available": END - 1.7e308, "out": 9e307, "coming": 9e307, "room": END - 1e307,
    }, rel=1e-13)
    coming = QuantityLevels.as_own_arcs_leave(QuantityLevels.standing(place, -END, [of("real", put=1e308)]), put=1e308)
    assert told(coming)["room"] == pytest.approx(1.595386269724631e308, rel=1e-14)
    between = QuantityLevels.standing(place, 0.0, [*before_a_set(of("real", 1e308)), of("real", 1e308)])
    left = QuantityLevels.as_own_arcs_leave(between, take=7e307, put=8e307)
    assert (left.amount, told(left)["room"]) == (-1.7e308, pytest.approx(1.3976931348623157e308, rel=1e-14))


def test_the_room_an_own_take_leaves_counts_all_of_a_take_that_a_tolerance_lets_past_the_range():
    place = limits("real", -END, 0.0, absolute_tolerance=1e307)
    standing = QuantityLevels.standing(place, -1e308, [of("real", put=3e307)])
    assert QuantityJudging.take(standing, 8.5e307) == ()
    left = QuantityLevels.as_own_arcs_leave(standing, take=8.5e307)
    assert (left.amount, QuantityLevels.room(left)) == (-END, pytest.approx(1.55e308, rel=1e-14))


def test_the_sums_kept_and_added_to_are_those_added_up_afresh():
    """Past the range, and once they have passed it."""
    chooser = random.Random(7)
    for _ in range(200):
        holds = [
            of("real", chooser.choice([None, 1e308 * chooser.random(), 5e-324, 0.1]), chooser.choice([None, END * chooser.random()]))
            for _ in range(5)
        ]
        holds = [*before_a_set(*holds[:2]), *holds[2:]]
        one_by_one = QuantityHolds.totals("real", ())
        for hold in holds:
            one_by_one = QuantityHolds.and_one_more(one_by_one, hold)
        assert one_by_one == QuantityHolds.totals("real", holds) == QuantityHolds.totals("real", iter(holds))


def test_a_figure_whose_steps_all_stay_within_the_range_is_what_plain_steps_give():
    """To the bit, also where a step of another figure of the same level passes it."""
    chooser, within, past = random.Random(83), 0, 0
    for _ in range(4000):
        minimum = chooser.choice([-END, -1e308, -1.0])
        place = limits("real", minimum, chooser.choice([END, 1e308]))
        number = max(minimum, 1e308 * chooser.uniform(-1, 1))
        holds = [
            of("real", chooser.choice([None, 0.1, 9e307 * chooser.random()]), chooser.choice([None, 0.3, 9e307 * chooser.random()]))
            for _ in range(chooser.randint(0, 4))
        ]
        standing = QuantityLevels.standing(place, number, holds)
        figures = told(standing)
        out = coming = 0.0
        for hold in holds:
            out, coming = out + hold.take, coming + hold.coming
        amount = number - out
        plain = {
            "amount": amount, "available": amount - minimum, "room": QuantityLevels.top(place) - amount - out - coming,
            "out": out, "coming": coming,
        }
        for name, figure in plain.items():
            if math.isfinite(figure):
                within += 1
                assert figures[name] == (figure if name == "amount" else max(figure, 0.0)), name
            else:
                past += 1
        if Fraction(number) - sum(Fraction(hold.take) for hold in holds) >= -Fraction(END):  # as where the takes fitted
            assert figures == pytest.approx(exactly(place, number, holds), rel=1e-9, abs=1e295)
    assert within > 10000 and past > 500


# --- what is compared with them ---


def test_a_take_and_a_put_that_fit_are_not_held_back():
    place = limits("real", -END, END)
    drawn = QuantityLevels.standing(place, END, [of("real", 1e308)] * 2)
    assert QuantityJudging.take(drawn, 1.5e308) == ()
    [held] = QuantityJudging.take(drawn, 1.7e308)
    assert (held.by, held.had) == ("minimum", QuantityLevels.available(drawn))
    low = QuantityLevels.standing(limits("real", -1e308, 1e308), -1e308, [of("real", put=9e307)])
    assert QuantityJudging.put(low, 1e308) == () != QuantityJudging.put(low, 1.2e308)


def test_what_a_read_a_survey_and_an_inhibitor_are_judged_by_is_what_is_there():
    place, taken = limits("real", -END, END), of("real", 5e307)
    there = QuantityLevels.standing(place, END, [*before_a_set(of("real", 1e308)), taken, taken])
    assert there.amount == pytest.approx(7.976931348623157e307)
    assert QuantityJudging.read(there, 7e307) == () != QuantityJudging.read(there, 9e307)
    assert QuantityJudging.inhibitor(there, 9e307) == () != QuantityJudging.inhibitor(there, 7e307)
    beside = QuantityLevels.standing(place, END, [of("real", 9e307)] * 2)
    assert QuantityJudging.read(beside, 1.0)[0].had == beside.amount == QuantityJudging.surveyed(beside)
    assert QuantityJudging.surveyed(beside) == pytest.approx(-2.3068651376843e305, rel=1e-10)
    assert QuantityJudging.survey(beside, -1e306) == ()
    assert QuantityJudging.survey(beside, -1e305) != ()


def test_a_put_beside_a_take_is_judged_by_the_room_that_take_leaves():
    """The room before the take is 0 to the last bit, and what the take leaves is exactly the take."""
    place = limits("real", -END, 1e308)
    standing = QuantityLevels.standing(place, 0.0, [*before_a_set(of("real", 5e307)), of("real", put=5e307)])
    assert QuantityLevels.room(standing) == 0.0
    left = QuantityLevels.room(QuantityLevels.as_own_arcs_leave(standing, take=1.5e308))
    assert left == pytest.approx(1.5e308) and QuantityJudging.put(standing, left, 1.5e308) == ()


def test_as_much_as_fits_and_the_times_of_a_batch_go_by_the_right_figures():
    drawn = QuantityLevels.standing(limits("real", -END, END), END, [of("real", 1e308)] * 2)
    assert NamedAmounts.as_much_as_fits((NamedAmountAt(standing=drawn, takes=True),)) == QuantityLevels.available(drawn)
    assert BatchAmounts.most_times((BatchAmountsAt(standing=drawn, take=1e307),), 100) == 15
    low = QuantityLevels.standing(limits("real", -1e308, 1e308), -1e308, [of("real", put=9e307)])
    assert BatchAmounts.most_times((BatchAmountsAt(standing=low, put=1e307),), 100) == 11


# --- a set ---


def test_a_set_that_comes_to_no_more_than_the_capacity_is_done():
    place, holds = limits("real", -END), [of("real", 1e308)] * 2
    assert QuantityWrites.set_to(place, END, holds, -1e308).number == -1e308
    assert QuantityWrites.set_to(place, -END, [of("real", put=1e308)] * 2, -1e308).number == -1e308


def test_a_set_comes_to_what_is_out_and_what_is_coming_besides():
    holds = [*before_a_set(*[of("real", 1e308)] * 2), of("real", put=5e307)]
    [refused] = QuantityWrites.set_to(limits("real", -END, 1e308), -1.5e308, holds, -1e308).refused
    assert (refused.asked, refused.had) == (pytest.approx(1.5e308, rel=1e-14), 1e308)


@pytest.mark.parametrize("capacity, value, asked", [
    (None, 0.0, END), (END, END, END), (None, -1e307, END), (1e307, -1e308, 1e308), (5e307, -1.4e308, 6e307),
])
def test_a_set_that_comes_to_more_is_refused_and_told_what_it_comes_to(capacity, value, asked):
    """Above the range the end of the range, also where that is the capacity."""
    place = limits("real", -END, capacity)
    refused = QuantityWrites.set_to(place, -1e308, before_a_set(*[of("real", 1e308)] * 2), value).refused
    assert [refusal.reason for refusal in refused] == ["place_full"]
    assert (refused[0].asked, refused[0].had) == (pytest.approx(asked, rel=1e-14), QuantityLevels.top(place))


def test_a_sum_within_the_range_is_compared_by_the_difference_allowed_as_any_other_is():
    place, holds = limits("real", -END, 1e308), before_a_set(*[of("real", 1e308)] * 2)
    assert QuantityWrites.set_to(place, -1e308, holds, -9.99999999e307).number == -9.99999999e307
    assert QuantityWrites.set_to(place, -1e308, holds, -9.9999e307).refused[0].asked == pytest.approx(1.00001e308)


# --- a save ---


@pytest.mark.parametrize("number, right", [(-1e308, 1e308), (-1.7e308, 3e307), (0.0, END), (-END, 2.023068651376843e307)])
def test_a_save_writes_the_number_with_what_was_taken_before_a_set(number, right):
    place, holds = limits("real", -END), before_a_set(*[of("real", 1e308)] * 2)
    saved = QuantityNumbers.saved(place, number, holds)
    assert saved == pytest.approx(right, rel=1e-14, abs=0)
    left = number
    for hold in holds:
        left = QuantityNumbers.failed(place, left, hold)
    assert saved == pytest.approx(left, rel=1e-14, abs=0), "as every firing failing leaves it"


# --- a level that is checked ---


@pytest.mark.parametrize("number, holds", [
    (END, [of("real", 1e308)] * 2), (-END, [of("real", put=1e308)] * 2),
    (0.0, [*before_a_set(of("real", 1e308)), of("real", 1e308)]), (-1e308, [of("real", put=9e307)]),
])
def test_the_level_of_a_place_is_one_that_a_level_accepts(number, holds):
    level: Any = QuantityLevels.level(QuantityLevels.standing(limits("real", -END, END), number, holds))
    assert Level[float](**level.model_dump()) == level == Level[float].model_validate(level)


def test_a_level_by_hand_with_a_figure_at_the_end_of_the_range_has_no_more_room_than_the_others_leave():
    figures = {"amount": -END, "out": END, "minimum": -END, "capacity": END}
    assert Level[float](**figures).room == END
    assert Level[float](**figures, room=1e308).room == 1e308
    with pytest.raises(ValueError, match="a room of 7.976931348623157e[+]307, its capacity"):
        Level[float](**{**figures, "amount": -7.976931348623157e307, "room": 1e308})
    with pytest.raises(ValueError, match="a room of"):
        Level[float](**{**figures, "out": 1e308, "room": 1e308})
    with pytest.raises(ValueError, match="a room of 5, its capacity"):
        Level(amount=BOTTOM, minimum=BOTTOM, capacity=BOTTOM + 5, room=6)


def test_a_level_by_hand_works_out_a_room_whose_steps_pass_the_range():
    made = Level[float](amount=-1e308, coming=9e307, minimum=-1e308, capacity=1e308)
    assert made.room == pytest.approx(1.1e308, rel=1e-14)


def test_the_level_of_a_place_that_a_tolerance_let_stand_past_the_range_is_accepted():
    place = limits("real", -END, 0.0, absolute_tolerance=1e307)
    standing = QuantityLevels.standing(place, -1e308, [])
    assert QuantityJudging.take(standing, 8.5e307) == ()
    level: Any = QuantityLevels.level(QuantityLevels.standing(place, -1e308, [of("real", 8.5e307)]))
    assert (level.amount, level.room) == (-END, pytest.approx(1e308))
    assert Level[float].model_validate(level) == level


# --- in a net ---


def net_of(place: QuantitativePlace, *transitions: Transition) -> Net:
    return NetOperations.build([place, *transitions], exposed=True, record_events=True)


def moves(name: str, take: Optional[float] = None, put: Optional[float] = None) -> Transition:
    """A transition that waits for its launch, so that a firing reserved holds what it moves."""
    return Transition(
        name, lambda: None, waits_for_launch=True, inline=True, auto_concurrency=9,
        inputs=[] if take is None else [Arcs.take("drawn", "Vat", amount=take)],
        outputs=[] if put is None else [Arcs.output("poured", "Vat", amount=put)],
    )


def fire(net: Net, *names: str) -> None:
    async def go() -> None:
        for name in names:
            await NetOperations.fire(net, name)
    asyncio.run(go())


def test_a_third_firing_takes_what_two_have_left_far_below_0():
    net = net_of(QuantitativePlace("Vat", "real", END, minimum=-END), moves("Draw", take=1e308), moves("Sip", take=1.5e308))
    fire(net, "Draw", "Draw")
    assert NestedNets.level(net, "Vat").amount == pytest.approx(-2.023068651376843e307, rel=1e-14)
    fire(net, "Sip")
    assert NestedNets.level(net, "Vat").amount == pytest.approx(-1.7023068651376843e308, rel=1e-14)


def test_a_refusal_quotes_the_figures_that_are_there():
    net = net_of(QuantitativePlace("Vat", "real", 0.0, minimum=-END), moves("Draw", take=1e308))
    fire(net, "Draw")
    NestedNets.set_amount(net, "Vat", 0.0)
    fire(net, "Draw")
    NestedNets.add_amount(net, "Vat", 5e307)
    assert NestedNets.level(net, "Vat").amount == -5e307
    with pytest.raises(PlaceFullError, match="so it has room for 2.97693134862315[0-9]*e[+]307 and not for 5e[+]307") as full:
        NestedNets.add_amount(net, "Vat", 5e307)
    assert full.value.held == pytest.approx(1.5e308) and full.value.present == -5e307
    with pytest.raises(PlaceFullError, match="comes to 1.7976931348623157e[+]308") as over:
        NestedNets.set_amount(net, "Vat", 0.0)
    assert over.value.held == END
    NestedNets.set_amount(net, "Vat", -1e308)
    assert NestedNets.level(net, "Vat").amount == -1e308


def test_a_binding_function_is_told_the_room_there_is_and_may_use_it():
    told: list[float] = []

    def as_told(poured: AmountArc[float]) -> dict[str, float]:
        assert poured.level.room is not None
        told.append(poured.level.room)
        return {"much": poured.level.room}

    fill = Transition(
        "Fill", None, outputs=[Arcs.output("poured", "Vat", amount="much")], waits_for_launch=True,
        binding_function=BindingFunctions.function(as_told),
    )
    net = net_of(QuantitativePlace("Vat", "real", -1e308, minimum=-1e308, capacity=1e308), moves("Pour", put=9e307), fill)
    fire(net, "Pour", "Fill")
    assert told[-1] == pytest.approx(1.1e308, rel=1e-14)
    assert NestedNets.level(net, "Vat").room == 0.0


def test_a_transition_function_may_give_any_amount_there_is_room_for():
    fill = Transition(
        "Fill", lambda: Results(poured=1.5e308), inline=True,
        outputs=[Arcs.output("poured", "Vat", at_most="any")],
    )
    net = net_of(QuantitativePlace("Vat", "real", -1e308, minimum=-1e308), moves("Pour", put=9e307), fill)
    fire(net, "Pour", "Fill")
    assert NestedNets.level(net, "Vat").amount == pytest.approx(5e307)


def test_a_saved_marking_has_the_number_with_what_was_taken_before_a_set():
    net = net_of(QuantitativePlace("Vat", "real", END, minimum=-END), moves("Draw", take=1e308))
    fire(net, "Draw", "Draw")
    NestedNets.set_amount(net, "Vat", -1e308)
    assert net.export_marking()["Vat"] == pytest.approx(1e308)


# --- whole numbers ---


def test_whole_numbers_are_exact_at_the_ends_of_64_bits():
    """Each figure, what a set comes to and what a save writes, against exact integers."""
    chooser = random.Random(64)
    ends = [BOTTOM, BOTTOM + 1, -(2**62), 0, 2**62, TOP - 1, TOP]
    passed = 0
    for _ in range(4000):
        minimum, number, capacity = sorted(chooser.choices(ends, k=3))
        place = limits("whole", minimum, chooser.choice([None, capacity]))
        holds = [
            of("whole", *(chooser.choice([None, 1, 2**62, TOP - 1, TOP]) for _ in range(2))) for _ in range(chooser.randint(0, 4))
        ]
        holds = [*before_a_set(*holds[:1]), *holds[1:]] if chooser.random() < 0.5 else holds
        standing = QuantityLevels.standing(place, number, holds)
        right = exactly(place, number, holds)
        if place.capacity is None:
            right["coming"] = 0
        assert told(standing) == right
        value, top = chooser.choice(ends), QuantityLevels.top(place)
        whole = value + sum(hold.take + hold.coming for hold in holds)
        passed += whole > TOP
        full = [refusal for refusal in QuantityWrites.set_to(place, number, holds, value).refused if refusal.reason == "place_full"]
        assert [(refusal.asked, refusal.had) for refusal in full] == ([(min(whole, TOP), top)] if whole > top else [])
        back = number + sum(hold.take for hold in holds if hold.before_set)
        assert QuantityNumbers.saved(place, number, holds) == min(back, top)
    assert passed > 500
