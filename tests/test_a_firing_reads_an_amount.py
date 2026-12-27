"""A firing reads a fixed amount of a quantitative place and holds it until it ends, surveys what is
there and holds nothing, and is inhibited by an amount: ``Arcs.read(..., amount=5)``,
``Arcs.read(..., amount="all")`` and ``Arcs.inhibit(..., amount=5)``."""

import asyncio
import copy
import datetime
import pickle
import threading
from typing import Any, Optional

import pytest

from counting_calls import library_calls
from petritype import (
    AmountArc, AmountBeingReadError, Arcs, BelowMinimumError, Clock, FreeTokenWaiting, Guards, HeldBack, Level, Net, NestedNets,
    NetOperations, NotEnabledError, Place, Priorities, QuantitativePlace, RemoveAmount, RunContext, Runner, SetAmount, Timings,
    TokensBeingReadError, Transition, TransitionStatuses, WaitingHolder,
)
from petritype.core.net_components import PlaceLimits, _AmountArcs, _QuantitativePlaces
from petritype.core.quantities import QuantityHolds
from petritype.core.waiting import WaitingAmount

pytestmark = pytest.mark.asyncio

START = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)


def nothing(**_: Any) -> None:
    return None


def fails(**_: Any) -> None:
    raise RuntimeError("the gauge is broken")


def move(name: str, *arcs: Any, function: Any = nothing, waits: bool = False, **declared: Any) -> Transition:
    """A transition of ``arcs``, whose firings wait for their launch where it ``waits``."""
    if waits:
        declared = {"waits_for_launch": True, "auto_concurrency": 20, **declared}
    outputs = [arc for arc in arcs if type(arc).__name__ == "OutputArc"]
    return Transition(
        name, function, inline=True, inputs=[arc for arc in arcs if arc not in outputs], outputs=outputs, **declared,
    )


def take(amount: Any, place: str = "Vat") -> Any:
    return Arcs.take("taken", place, amount=amount)


def read(amount: Any, place: str = "Vat") -> Any:
    return Arcs.read("gauge", place, amount=amount)


def survey(at_least: Any = None, place: str = "Vat") -> Any:
    return Arcs.read("rest", place, amount="all", at_least=at_least)


def enabling(net: Net, name: str) -> tuple[bool, int, bool]:
    found = TransitionStatuses.of(net, name)
    assert found == TransitionStatuses.of_net(net)[name]
    return found.enabling.enabled, found.enabling.enabling_degree, found.enabling.waiting_for_free_token


WAITING = (True, 0, True)
NOT_ENABLED = (False, 0, False)


def enabled(net: Net, name: str) -> bool:
    return TransitionStatuses.of(net, name).enabling.enabled


async def fire(net: Net, name: str, times: int = 1) -> list[int]:
    return [(await NetOperations.fire(net, name)).id for _ in range(times)]


async def no_binding(net: Net, name: str) -> None:
    """``name`` has no binding, and no limit is said to hold it back."""
    assert enabling(net, name) == NOT_ENABLED and TransitionStatuses.of(net, name).held_back is None
    with pytest.raises(NotEnabledError, match="is not enabled: no binding"):
        await NetOperations.fire(net, name)


# --- a read ---


@pytest.mark.parametrize("kind, present, limits, amount, enables", [
    ("whole", 5, {}, 5, True), ("whole", 4, {}, 5, False), ("whole", 5, {"minimum": 4}, 5, True),
    ("whole", 5, {"minimum": 9}, 5, True), ("real", 0.3, {}, 0.3, True), ("real", 0.3, {}, 0.300001, False),
    ("real", 0.29999999999999993, {}, 0.3, True), ("real", 0.5, {"absolute_tolerance": 0.25}, 0.75, True),
    ("real", 0.49999, {"absolute_tolerance": 0.25}, 0.75, False),
])
async def test_a_read_enables_while_at_least_its_amount_is_present_whatever_the_minimum(kind, present, limits, amount, enables):
    net = NetOperations.build([QuantitativePlace("Vat", kind, present, **limits), move("Look", read(amount))])
    assert enabled(net, "Look") == enables
    if enables:
        await fire(net, "Look")
    else:
        await no_binding(net, "Look")
    assert NestedNets.level(net, "Vat").amount == present, "a read moves nothing"


@pytest.mark.parametrize("kind", ["whole", "real"])
@pytest.mark.parametrize("ends", ["lands", "fails", "is cancelled"])
async def test_a_read_is_held_from_the_firing_s_first_moment_until_it_ends(kind, ends):
    net = NetOperations.build([
        QuantitativePlace("Vat", kind, 7, minimum=1), move("Look", read(5), waits=True, function=fails if ends == "fails" else nothing),
        move("Pour", take(3)),
    ], exposed=True)
    [reader] = await fire(net, "Look")
    level = NestedNets.level(net, "Vat")
    assert (level.amount, level.out, level.reading, level.available) == (7, 0, 5, 2)
    assert enabling(net, "Pour") == WAITING
    if ends == "is cancelled":
        await NetOperations.cancel(net, firing=reader)
    else:
        await NetOperations.launch(net, firing=reader)
    level = NestedNets.level(net, "Vat")
    assert (level.amount, level.reading, level.available) == (7, None, 6)
    assert enabling(net, "Pour") == (True, 1, False)
    await fire(net, "Pour")
    assert NestedNets.level(net, "Vat").amount == 4


async def test_a_read_that_ends_leaves_a_number_near_a_limit_as_it_is():
    net = NetOperations.build([QuantitativePlace("Vat", "real", 1.875, capacity=2.0, absolute_tolerance=0.25), move("Look", read(1.0))])
    await fire(net, "Look")
    assert NestedNets.level(net, "Vat").amount == 1.875


async def test_reads_are_shared_and_the_largest_is_held_and_not_the_sum():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), move("Low", read(2), waits=True), move("High", read(5), waits=True), move("Pour", take(1)),
    ])
    assert enabling(net, "High")[1] == 20, "every firing reads the same"
    low, high = await fire(net, "Low"), await fire(net, "High", 2)
    assert NestedNets.level(net, "Vat").reading == 5
    await fire(net, "Pour")
    assert enabling(net, "Pour") == WAITING
    await NetOperations.launch(net, firing=high[1])
    assert enabling(net, "Pour") == WAITING, "the other still reads 5"
    await NetOperations.launch(net, firing=high[0])
    assert NestedNets.level(net, "Vat").reading == 2 and enabling(net, "Pour") == (True, 1, False)
    await NetOperations.launch(net, firing=low[0])
    assert NestedNets.level(net, "Vat").reading is None


async def test_every_try_keeps_what_a_firing_reads_while_others_wait():
    tried: list[Any] = []

    def look(gauge: AmountArc) -> None:
        tried.append(gauge)
        if len(tried) < 3:
            raise RuntimeError("the gauge is broken")

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 7), move("Pour", take(3), waits=True),
        move("Look", read(5), function=look, tries=3, wait_between_tries=Timings.after(datetime.timedelta(seconds=9))),
    ], exposed=True, clock=Clock.simulated(START, rate=0))
    await fire(net, "Look")
    assert enabling(net, "Pour") == WAITING, "between tries the firing still reads"
    NestedNets.add_amount(net, "Vat", 10)
    assert enabling(net, "Pour") == (True, 4, False), "17 present, and 5 are to stay"
    for _ in range(2):
        assert NestedNets.level(net, "Vat").reading == 5
        NetOperations.advance(net)
        await NetOperations.catch_up(net)
    assert tried == [AmountArc(arc_amount=5, level=Level(amount=7, reading=5))] * 3, "the level of the first moment"
    assert NestedNets.level(net, "Vat").reading is None


async def test_what_an_abandoned_function_s_firing_read_is_free_at_once():
    gate, begun = threading.Event(), threading.Event()

    def look(gauge: AmountArc) -> None:
        begun.set()
        assert gate.wait(30)

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5), move("Pour", take(3)), Transition("Look", look, inputs=[read(5)]),
    ])
    try:
        await fire(net, "Look")
        assert begun.wait(30) and enabling(net, "Pour") == WAITING
        await NetOperations.cancel_in_flight(net)
        assert enabling(net, "Pour") == (True, 1, False), "a function is handed numbers, which are copies"
    finally:
        gate.set()
    await NetOperations.until_returned(net)


async def test_a_take_and_a_read_of_one_transition_at_one_place_add_up():
    for present, enables in ((8, True), (7, False)):
        net = NetOperations.build([QuantitativePlace("Vat", "whole", present, minimum=1), move("Taste", take(3), read(5), waits=True)])
        assert enabled(net, "Taste") == enables
        if not enables:
            await no_binding(net, "Taste")
    net = NetOperations.build([QuantitativePlace("Vat", "whole", 7, minimum=6), move("Taste", take(1), read(5))])
    await fire(net, "Taste")
    assert NestedNets.level(net, "Vat").amount == 6, "the minimum is left where it is the larger"


# --- a take that waits for a read ---


async def test_a_take_that_fits_but_for_a_read_waits_and_launches_when_the_read_ends():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), Place("Slips", str, ["a"]), move("Low", read(2), waits=True),
        move("High", read(5), waits=True), move("Pour", take(3), auto_concurrency=9),
    ])
    first, second, third = [*await fire(net, "Low"), *await fire(net, "High", 2)]
    assert enabling(net, "Pour") == WAITING and TransitionStatuses.of(net, "Pour").held_back is None
    assert TransitionStatuses.of(net, "Pour").firable
    with pytest.raises(AmountBeingReadError) as refused:
        await fire(net, "Pour")
    refusal = refused.value
    assert (refusal.reason, refusal.transition, refusal.holder, refusal.firing) == ("amount_being_read", "Pour", "High", second), (
        "the firing that reads most, the lowest id of several"
    )
    assert (refusal.place, refusal.amount, refusal.present, refusal.reading) == ("Vat", 3, 6, 5)
    words = (
        f"transition 'Pour' waits for a read to end: firing {second} of transition 'High' reads 5 of the 6 that place 'Vat' "
        f"holds, until it lands, so 1 may be taken and not the 3 of input arc 'taken'"
    )
    assert str(refusal) == f"firing 'Pour' by name is refused: {words}. Fire it again once that firing has landed."
    for firing in (first, second):
        await NetOperations.launch(net, firing=firing)
        assert enabling(net, "Pour") == WAITING
    await NetOperations.launch(net, firing=third)
    assert enabling(net, "Pour") == (True, 2, False)
    await fire(net, "Pour")
    assert NestedNets.level(net, "Vat").amount == 3


async def test_a_net_says_that_it_waits_for_an_amount_being_read():
    gate, begun = threading.Event(), threading.Event()

    def look(gauge: AmountArc) -> None:
        begun.set()
        assert gate.wait(30)

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), move("Pour", take(3)), Transition("Look", look, inputs=[read(5)]),
    ])
    try:
        [firing] = await fire(net, "Look")
        assert begun.wait(30)
        assert NetOperations.waiting(net) == FreeTokenWaiting(
            words=(
                f"transition 'Pour' waits for a read to end: firing {firing} of transition 'Look' reads 5 of the 6 that place "
                f"'Vat' holds, until it lands, so 1 may be taken and not the 3 of input arc 'taken'. Fire it again once that "
                f"firing has landed"
            ),
            transition="Pour", token=None, amount=WaitingAmount(place="Vat", amount=3), use="take",
            holder=WaitingHolder(firing=firing, transition="Look", path=(), state="reads"),
        )
    finally:
        gate.set()
    await Runner.run(RunContext(net=net))
    assert NestedNets.level(net, "Vat").amount == 0, "once the read ended both takes went"


async def test_a_take_that_rounding_alone_parts_from_what_a_read_leaves_does_not_wait():
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 0.3), move("Look", read(0.1), waits=True, auto_concurrency=1), move("Sip", take(0.2)),
    ])
    await fire(net, "Look")
    assert NestedNets.level(net, "Vat").available == 0.19999999999999998
    await fire(net, "Sip")
    assert NestedNets.level(net, "Vat").amount == 0.3 - 0.2


async def test_a_take_that_waits_for_a_read_by_more_than_rounding_tells_the_firing_its_cancel():
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 0.3), move("Look", read(0.1), waits=True, auto_concurrency=1), move("Pour", take(0.201)),
    ])
    [reader] = await fire(net, "Look")
    with pytest.raises(AmountBeingReadError, match="so 0.19999999999999998 may be taken and not the 0.201 of input arc 'taken'. Fire it"):
        await fire(net, "Pour")
    net._live[reader].cancel = True
    waiting = NetOperations.waiting(net)
    assert isinstance(waiting, FreeTokenWaiting) and waiting.holder.cancel_asked


async def test_a_waiting_take_that_a_minimum_a_room_or_a_missing_token_holds_back_too_is_not_enabled():
    def build(*pour: Any, minimum: int = 0) -> Net:
        return NetOperations.build([
            QuantitativePlace("Vat", "whole", 6, minimum=minimum), QuantitativePlace("Tank", "whole", 4, capacity=5),
            Place("Slips", str), move("Look", read(5), waits=True), move("Pour", *pour),
        ])

    full = build(take(3), Arcs.output("mix", "Tank", amount=2))
    await fire(full, "Look")
    assert enabling(full, "Pour") == NOT_ENABLED and TransitionStatuses.of(full, "Pour").held_back.arc == "mix"
    short = build(take(3), Arcs.take("slip", "Slips"))
    await fire(short, "Look")
    await no_binding(short, "Pour")
    low = build(take(3), minimum=4)
    await fire(low, "Look")
    assert enabling(low, "Pour") == NOT_ENABLED


async def test_a_token_in_use_is_named_before_an_amount_being_read():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), Place("Slips", str, ["a"]),
        move("Look", read(5), Arcs.read("slip", "Slips"), waits=True), move("Pour", take(3), Arcs.take("slip", "Slips")),
    ])
    await fire(net, "Look")
    assert enabling(net, "Pour") == WAITING
    with pytest.raises(TokensBeingReadError):
        await fire(net, "Pour")


async def test_a_waiting_take_s_delay_counts_and_it_holds_lower_priorities_back():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), Place("Slips", str, ["a"]), move("Look", read(5), waits=True),
        move("Pour", take(3), timing=Timings.after(datetime.timedelta(minutes=5)), priority=5),
        move("Bin", Arcs.take("slip", "Slips")),
    ], clock=Clock.simulated(START, rate=0))
    assert TransitionStatuses.of(net, "Pour").enabled_since == START
    await fire(net, "Look")
    status = TransitionStatuses.of(net, "Pour")
    assert (status.enabled_since, status.due) == (START, START + datetime.timedelta(minutes=5))
    ready = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), Place("Slips", str, ["a"]), move("Look", read(5), waits=True, priority=9),
        move("Pour", take(3), priority=5), move("Bin", Arcs.take("slip", "Slips")),
    ])
    await fire(ready, "Look")
    assert TransitionStatuses.of(ready, "Bin").outranked_by is not None


async def test_a_further_firing_of_the_enabling_degree_leaves_what_the_earlier_ones_read():
    net = NetOperations.build([QuantitativePlace("Vat", "whole", 10), move("Taste", take(2), read(5), auto_concurrency=9)])
    assert enabling(net, "Taste") == (True, 2, False), "they leave 8 and 6, and a third would leave 4"
    filling = NetOperations.build([
        QuantitativePlace("Vat", "whole", 1, capacity=6),
        move("Fill", read(1), Arcs.output("new", "Vat", amount=2), auto_concurrency=9),
    ])
    assert enabling(filling, "Fill") == (True, 2, False), "and what each puts is counted too"


# --- a survey ---


@pytest.mark.parametrize("kind", ["whole", "real"])
async def test_a_survey_hands_what_the_firing_s_own_take_and_read_leave_and_holds_nothing(kind):
    handed: list[Any] = []

    def taste(taken: Any, gauge: Any, rest: Any) -> None:
        handed.append((taken.arc_amount, gauge.arc_amount, rest.arc_amount))
        assert taken.level == gauge.level == rest.level, "one shape, of one place"

    net = NetOperations.build([
        QuantitativePlace("Vat", kind, 10), move("Taste", take(2), read(5), survey(), waits=True, function=taste),
        move("Look", survey(), waits=True), move("Pour", take(3)),
    ], exposed=True)
    firings = await fire(net, "Taste", 2)
    for firing in firings:
        await NetOperations.launch(net, firing=firing)
    assert handed == [(2, 5, 3), (2, 5, 1)], "as each firing's first moment left it"
    await fire(net, "Look", 3)
    level = NestedNets.level(net, "Vat")
    assert (level.amount, level.out, level.reading) == (6, 0, None)
    assert enabling(net, "Pour") == (True, 1, False)
    NestedNets.set_amount(net, "Vat", 4)  # a survey refuses no write


@pytest.mark.parametrize("kind, present, limits, at_least, enables", [
    ("whole", 3, {}, 3, True), ("whole", 2, {}, 3, False), ("whole", 0, {}, None, True), ("whole", 0, {}, 0, True),
    ("whole", -500, {"minimum": -500}, None, True), ("whole", -500, {"minimum": -500}, 0, False),
    ("whole", -500, {"minimum": -500}, -500, True), ("real", 0.3, {}, 0.300001, False),
    ("real", 0.3, {}, 0.30000000000000004, True),
    ("real", 0.5, {"absolute_tolerance": 0.25}, 0.75, True), ("real", 0.49999, {"absolute_tolerance": 0.25}, 0.75, False),
])
async def test_a_survey_enables_while_it_hands_at_least_its_least(kind, present, limits, at_least, enables):
    handed: list[Any] = []

    def look(rest: Any) -> None:
        handed.append(rest.arc_amount)

    net = NetOperations.build([QuantitativePlace("Vat", kind, present, **limits), move("Look", survey(at_least), function=look)])
    if enables:
        assert enabling(net, "Look") == (True, 1, False)
        await fire(net, "Look")
        assert handed == [present]
    else:
        await no_binding(net, "Look")


async def test_a_survey_s_least_counts_what_the_firing_s_own_arcs_leave():
    for at_least, enables in ((1, True), (2, False)):
        net = NetOperations.build([QuantitativePlace("Vat", "whole", 8), move("Taste", take(2), read(5), survey(at_least))])
        assert enabled(net, "Taste") == enables


async def test_a_balance_below_0_is_surveyed_once_a_take_has_gone():
    handed: list[Any] = []

    def pay(taken: AmountArc, rest: AmountArc) -> None:
        handed.append(rest.arc_amount)

    def bank(amount: int) -> Net:
        return NetOperations.build([QuantitativePlace("Vat", "whole", 100, minimum=-500), move("Pay", take(amount), survey(), function=pay)])

    await fire(bank(600), "Pay")
    assert handed == [-500]
    assert TransitionStatuses.of(bank(601), "Pay").held_back == HeldBack(limit="minimum", arc="taken", place="Vat", asked=601, had=600)


# --- an inhibitor ---


@pytest.mark.parametrize("kind, present, limits, amount, enables", [
    ("whole", 0, {}, None, True), ("whole", 1, {}, None, False), ("whole", 3, {}, 4, True), ("whole", 4, {}, 4, False),
    ("whole", -3, {"minimum": -5}, 1, True), ("real", 1.499999, {}, 1.5, True), ("real", 1.4999999999999998, {}, 1.5, False),
    ("real", 1.25, {"absolute_tolerance": 0.25}, 1.5, False), ("real", 1.24999, {"absolute_tolerance": 0.25}, 1.5, True),
])
async def test_an_inhibitor_enables_while_less_than_its_amount_is_present(kind, present, limits, amount, enables):
    net = NetOperations.build([
        QuantitativePlace("Vat", kind, present, **limits), move("Fill", Arcs.inhibit("full", "Vat", amount=amount)),
    ])
    if enables:
        assert enabling(net, "Fill") == (True, 1, False)
        await fire(net, "Fill")
        assert NestedNets.level(net, "Vat").amount == present
    else:
        await no_binding(net, "Fill")


async def test_an_inhibitor_that_declares_no_amount_is_asked_again_once_the_number_changes():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 1), move("Pour", take(1)), move("Fill", Arcs.inhibit("full", "Vat")),
    ], exposed=True)
    assert not enabled(net, "Fill")
    await fire(net, "Pour")
    assert enabled(net, "Fill")
    NestedNets.add_amount(net, "Vat", 1)
    assert not enabled(net, "Fill")


async def test_an_inhibitor_counts_what_is_read_or_would_be_taken_and_not_what_is_out():
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 2.4), move("Pour", take(1.0), waits=True), move("Look", read(1.0), waits=True),
        move("Fill", Arcs.inhibit("full", "Vat", amount=1.5)),
        move("Swap", take(1.0), Arcs.inhibit("full", "Vat", amount=1.4)),
    ])
    await no_binding(net, "Fill")
    [out] = await fire(net, "Pour")
    assert NestedNets.level(net, "Vat").amount == 1.4 and enabled(net, "Fill")
    await fire(net, "Look")
    assert enabled(net, "Fill")
    assert not enabled(net, "Swap"), "what its own firing would take is still there before it"
    await NetOperations.cancel(net, firing=out)
    assert not enabled(net, "Fill")


# --- the rules' own example ---


async def test_wine_that_is_tasted_poured_and_restocked():
    handed: list[int] = []

    def taste(taken: AmountArc, gauge: AmountArc, rest: AmountArc) -> None:
        handed.append(rest.arc_amount)

    def cellar() -> Net:
        return NetOperations.build([
            QuantitativePlace("Vat", "whole", 10, minimum=1),
            move("Taste", take(2), read(5), survey(1), waits=True, auto_concurrency=3, function=taste),
            move("Pour", take(3)),
            move("Restock", Arcs.inhibit("full", "Vat", amount=4), Arcs.output("new", "Vat", amount=7)),
        ], exposed=True)

    net = cellar()
    assert enabling(net, "Taste") == (True, 2, False)
    first = await fire(net, "Taste")
    assert NestedNets.level(net, "Vat") == Level(amount=8, out=2, minimum=1, reading=5)
    assert NestedNets.level(net, "Vat").available == 3 and enabling(net, "Pour") == (True, 1, False)
    with pytest.raises(AmountBeingReadError):
        NestedNets.remove_amount(net, "Vat", 4)
    with pytest.raises(AmountBeingReadError):
        NestedNets.set_amount(net, "Vat", 9)
    second = await fire(net, "Taste")
    assert NestedNets.level(net, "Vat").amount == 6 and enabling(net, "Pour") == WAITING
    with pytest.raises(AmountBeingReadError) as refused:
        await fire(net, "Pour")
    assert refused.value.firing == first[0]
    for firing in (*first, *second):
        await NetOperations.launch(net, firing=firing)
    assert handed == [3, 1] and NestedNets.level(net, "Vat").amount == 6 and not enabled(net, "Restock")
    await fire(net, "Pour")
    await fire(net, "Restock")
    assert NestedNets.level(net, "Vat").amount == 10

    one_out = cellar()
    await fire(one_out, "Taste")
    NestedNets.remove_amount(one_out, "Vat", 3)
    assert NestedNets.level(one_out, "Vat").amount == 5


async def test_a_set_waits_for_the_gauge():
    net = NetOperations.build([
        QuantitativePlace("Tank", "real", 6.0, minimum=1.0, capacity=10.0), move("Look", read(1.0, "Tank"), waits=True),
    ], exposed=True)
    [reader] = await fire(net, "Look")
    for number in (4.0, 6.0):
        with pytest.raises(AmountBeingReadError) as refused:
            NestedNets.set_amount(net, "Tank", number)
    assert (refused.value.firing, refused.value.holder, refused.value.transition) == (reader, "Look", None)
    await NetOperations.cancel(net, firing=reader)
    NestedNets.set_amount(net, "Tank", 4.0)


# --- writes, commands, saves ---


async def test_a_write_from_outside_leaves_what_firings_read():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 7, minimum=6), move("Low", read(2), waits=True), move("Look", read(5), waits=True),
    ], exposed=True)
    await fire(net, "Low")
    [reader] = await fire(net, "Look")
    with pytest.raises(BelowMinimumError) as refused:
        NestedNets.remove_amount(net, "Vat", 3)
    assert [type(each) for each in refused.value.also] == [AmountBeingReadError], "every reason"
    [reading] = refused.value.also
    assert (reading.firing, reading.holder, reading.reading) == (reader, "Look", 5)
    NestedNets.add_amount(net, "Vat", 1)
    NestedNets.remove_amount(net, "Vat", 2)
    for command, refusal in ((RemoveAmount("Vat", 3), BelowMinimumError), (SetAmount("Vat", 9), AmountBeingReadError)):
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(command)
        with pytest.raises(refusal):
            Runner.drain_inbox(ctx)
    assert NestedNets.level(net, "Vat").amount == 6


@pytest.mark.parametrize("copied", [copy.copy, copy.deepcopy, lambda net: pickle.loads(pickle.dumps(net))])
async def test_a_copy_has_no_reader(copied):
    net = NetOperations.build([QuantitativePlace("Vat", "whole", 7), Transition("Look", print, inputs=[read(5)], waits_for_launch=True)])
    await fire(net, "Look")
    assert net.export_marking() == {"Vat": 7}
    level = NestedNets.level(copied(net), "Vat")
    assert (level.amount, level.reading) == (7, None)
    with pytest.raises(ValueError):
        net.import_marking({"Vat": 3})


# --- what a function is handed ---


async def test_a_guard_a_priority_and_the_function_are_handed_the_one_shape():
    asked: list = []

    def noted(who: str, answer: Any) -> Any:
        def ask(gauge: Any, rest: Any) -> Any:
            asked.append((who, gauge, rest))
            return answer
        ask.__name__ = who
        return ask

    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 7, minimum=1, capacity=10),
        move("Look", take(2), read(3), survey(), Arcs.output("back", "Vat", amount=3), function=noted("look", None),
             guard=Guards.function(noted("guard", True)), priority=Priorities.function(noted("urgency", 1.0))),
    ])
    await fire(net, "Look")
    level = Level[float](amount=5.0, coming=1.0, minimum=1.0, capacity=10.0, reading=3.0)
    gauge, rest = AmountArc[float](arc_amount=3.0, level=level), AmountArc[float](arc_amount=2.0, level=level)
    assert asked == [(who, gauge, rest) for who in ("guard", "urgency", "look")], "each asked once"
    assert level.available == 2.0


async def test_a_waiting_transition_s_guard_and_priority_are_asked_with_the_read_counted():
    asked: list = []

    def guard(taken: Any) -> bool:
        asked.append(taken.level)
        return True

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), move("Look", read(5), waits=True),
        move("Pour", take(3), guard=Guards.function(guard)),
    ])
    await fire(net, "Look")
    assert enabling(net, "Pour") == WAITING
    assert asked[-1] == Level(amount=3, reading=5)


async def test_a_guard_that_names_a_read_is_asked_though_another_amount_does_not_fit():
    def low(gauge: Any) -> bool:
        return gauge.level.amount < 3

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), QuantitativePlace("Keg", "whole"),
        move("Pour", take(1, "Keg"), read(2), guard=Guards.function(low)),
    ])
    await no_binding(net, "Pour")


# --- every reason ---


async def told(net: Net, name: str) -> tuple[Optional[HeldBack], str]:
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(net, name)
    return TransitionStatuses.of(net, name).held_back, str(refused.value).split("is not enabled: ", 1)[1]


async def test_a_take_that_the_minimum_and_reads_forbid_is_told_every_reason():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6, minimum=4), move("Look", read(5), waits=True), move("Pour", take(3)),
        move("Taste", take(3), read(6)),
    ])
    await fire(net, "Look")
    held_back, words = await told(net, "Pour")
    others = HeldBack(limit="read", arc="taken", place="Vat", asked=3, had=1)
    assert held_back == HeldBack(limit="minimum", arc="taken", place="Vat", asked=3, had=2, also=(others,))
    assert words == (
        "place 'Vat' keeps 4 and holds 6, so 2 may be taken and not the 3 of input arc 'taken'; also, firings read 5 of the 6 "
        "that place 'Vat' holds, so 1 may be taken and not the 3 of input arc 'taken'"
    )
    held_back, words = await told(net, "Taste")
    assert held_back.also == (HeldBack(limit="own_read", arc="taken", place="Vat", asked=3, had=0), others)
    assert words.split("; also, ")[1] == (
        "input arc 'gauge' of the same transition reads 6 of the 6 that place 'Vat' holds, so 0 may be taken and not the 3 of "
        "input arc 'taken'"
    )


async def test_a_take_its_own_read_forbids_leaves_no_binding_whatever_a_minimum_elsewhere():
    net = NetOperations.build([
        QuantitativePlace("Keg", "whole", 3, minimum=3), QuantitativePlace("Vat", "whole", 6),
        move("Taste", Arcs.take("beer", "Keg", amount=1), take(3), read(5)),
    ])
    await no_binding(net, "Taste")


@pytest.mark.parametrize("arcs, words", [
    ([read(7)], "place 'Vat' holds 6, less than the 7 that input arc 'gauge' reads"),
    ([take(2), read(3), survey(2)], "input arc 'rest' would survey 1 at place 'Vat', less than its at_least 2"),
    ([Arcs.inhibit("full", "Vat", amount=5)],
     "place 'Vat' holds 6, and inhibitor arc 'full' lets its transition fire while less than 5 is there"),
    ([take(2), read(5)], "input arc 'gauge' of the same transition reads 5 of the 6 that place 'Vat' holds, so 1 may be taken and "
                         "not the 2 of input arc 'taken'"),
])
async def test_an_arc_that_is_not_met_has_words_for_a_launch_that_meets_a_changed_place(arcs, words):
    net = NetOperations.build([QuantitativePlace("Vat", "whole", 6), move("Taste", *arcs)])
    plan = PlaceLimits._plan(net, net.transitions[0])
    assert PlaceLimits._words(_AmountArcs.held_back(plan.amounts)) == words


async def test_a_limit_alone_has_nothing_beside_it():
    net = NetOperations.build([QuantitativePlace("Vat", "whole", 2), move("Pour", take(3))])
    held_back, words = await told(net, "Pour")
    assert held_back.also == () and "; also, " not in words
    assert HeldBack(limit="room", arc="out", place="Out").also == ()


# --- the cost ---


@pytest.mark.counts_calls
async def test_a_firing_that_reads_among_many_nets_makes_the_calls_it_makes_among_few():
    async def calls(size: int, at: int) -> int:
        net = NetOperations.build([Place("Vats", Net, [
            NetOperations.build([QuantitativePlace("Vat", "real", 9.0, port=True), move(
                "Look", take(1.0), read(5.0), survey(), Arcs.inhibit("full", "Vat", amount=10.0), Arcs.output("back", "Vat", amount=1.0),
            )]) for _ in range(size)
        ], nested=True, stepping="passive")], exposed=True)
        inner = net.place("Vats").tokens[at]
        await fire(inner, "Look")
        with library_calls() as count:
            await NetOperations.fire(inner, "Look")
        return count.calls

    few = await calls(3, 1)
    assert [await calls(300, at) for at in (0, 150, 299)] == [few] * 3


async def test_what_firings_read_is_worked_out_once_for_each_change():
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 9.0), move("Low", read(0.1), waits=True), move("High", read(0.3), waits=True),
        move("Look", survey(), waits=True),
    ])
    place: Any = net.place_named("Vat")

    def as_afresh() -> None:
        kept = _QuantitativePlaces.totals(place)
        assert kept == QuantityHolds.totals("real", [hold for _, hold in sorted(place._holds.items())])
        assert _QuantitativePlaces.totals(place) is kept, "asked again, it is not worked out again"

    for name in ("Low", "High", "Low", "Look"):
        await fire(net, name)
        assert place._totals is not None, "a firing that comes last is added to what was kept"
        as_afresh()
    assert len(place._holds) == 3, "a survey holds nothing"
    for name in ("High", "Low", "Look", "Low"):
        await NetOperations.launch(net, name)
        as_afresh()
