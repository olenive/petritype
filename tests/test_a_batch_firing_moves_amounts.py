"""A batch firing moves each fixed amount of its transition as many times as it does the transition,
in one multiplication: ``times`` is the most for which the whole firing fits, worked out from the
limits, together with what its tokens allow (rules/firing.md, rules/quantitative-places.md)."""

import datetime
import re
import sys
from typing import Any, Optional

import pytest

from counting_calls import library_calls
from petritype import (
    AmountArc, AmountBeingReadError, Arcs, Clock, FiringInfo, HeldBack, InputArc, Level, Net, NestedNets, NetOperations,
    NotEnabledError, Place, Priorities, QuantitativePlace, Results, Timings, Transition, TransitionStatuses,
)
from petritype.core.events import FiringAmount
from petritype.core.net_components import KeptAnswers
from petritype.core.quantities import BatchAmounts

pytestmark = pytest.mark.asyncio

START = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
END = sys.float_info.max  # the end of the range of a real number
TOP = 2**63 - 1  # and of a whole number


def nothing(**_: Any) -> None:
    return None


def batch(name: str, *arcs: Any, function: Any = nothing, **declared: Any) -> Transition:
    return Transition(
        name, function, inputs=[arc for arc in arcs if isinstance(arc, InputArc)],
        outputs=[arc for arc in arcs if not isinstance(arc, InputArc)],
        **{"batch": True, "inline": function is not None, **declared},
    )


def single(name: str, *arcs: Any, **declared: Any) -> Transition:
    return batch(name, *arcs, **{"batch": False, **declared})


def waiting(name: str, *arcs: Any, **declared: Any) -> Transition:
    return batch(name, *arcs, **{"waits_for_launch": True, "auto_concurrency": 20, **declared})


def take(amount: Any, place: str = "Syrup") -> Any:
    return Arcs.take("syrup", place, amount=amount)


def put(amount: Any, place: str = "Crates") -> Any:
    return Arcs.output("crate", place, amount=amount)


def syrup(present: Any, kind: Any = "whole", **limits: Any) -> QuantitativePlace:
    return QuantitativePlace("Syrup", kind, present, **limits)


def build(*nodes: Any, **declared: Any) -> Net:
    return NetOperations.build(list(nodes), record_events=True, **declared)


def figures(net: Net, place: str) -> tuple:
    level = NestedNets.level(net, place)
    return level.amount, level.out, level.coming


async def fire(net: Net, name: str = "Bottle") -> Optional[int]:
    """The times that one firing by name tells at its first moment."""
    net.drain_events()
    await NetOperations.fire(net, name)
    return net.drain_events()[0].times


def held_back(net: Net, name: str = "Bottle") -> Optional[HeldBack]:
    return TransitionStatuses.of(net, name).held_back


def degree(net: Net, name: str = "Bottle") -> tuple[bool, int]:
    enabling = TransitionStatuses.of(net, name).enabling
    return enabling.enabled, enabling.enabling_degree


# --- how many times ---


@pytest.mark.parametrize("kind, present, limits, amount, times, left", [
    ("real", 0.7, {}, 0.1, 7, 0.0), ("real", 0.7, {"minimum": 0.05}, 0.1, 6, 0.7 - 6 * 0.1),
    ("whole", 700, {}, 100, 7, 0), ("real", 0.3, {}, 0.1, 3, 0.0),
    ("whole", 10, {"minimum": 1}, 2, 4, 2), ("whole", -20, {"minimum": -30}, 3, 3, -29),
    ("whole", 2**63 - 1, {}, 1, 2**63 - 1, 0),
])
async def test_an_amount_alone_is_moved_the_most_times_that_fit(kind, present, limits, amount, times, left):
    net = build(syrup(present, kind, **limits), batch("Bottle", take(amount)))
    assert await fire(net) == times
    assert figures(net, "Syrup") == (left, 0, 0)
    assert degree(net) == (False, 0)


async def test_a_put_alone_beside_a_token_and_a_put_beside_a_take_bound_it():
    net = build(syrup(20), QuantitativePlace("Crates", "whole", 4, capacity=9), batch("Bottle", take(3), put(2)))
    assert await fire(net) == 2 and figures(net, "Syrup") == (14, 0, 0) and figures(net, "Crates") == (8, 0, 0)
    net = build(syrup(8, capacity=9), batch("Bottle", take(1), put(2, "Syrup")))
    assert await fire(net) == 1 and figures(net, "Syrup") == (9, 0, 0)


def orders(count: int) -> Place:
    return Place("Orders", str, [f"order {n}" for n in range(count)])


ORDER = Arcs.take("order", "Orders", list_of=1)


def bottling(function: Any = None, orders_waiting: int = 5, **declared: Any) -> Net:
    """Each time takes an order and 3 of syrup and puts 2 where there is room for 5."""
    def fills(order: list[str], syrup: AmountArc[int]) -> None:
        return None

    return build(orders(orders_waiting), syrup(20), QuantitativePlace("Crates", "whole", 4, capacity=9),
                 batch("Bottle", ORDER, take(3), put(2), function=function or fills, **declared))


async def test_whichever_of_tokens_and_amounts_allows_fewer_times_decides():
    handed = []

    def fills(order: list[str], syrup: AmountArc[int], firing: FiringInfo) -> None:
        handed.append((order, syrup, firing.times))

    net = bottling(fills, waits_for_launch=True)
    assert await fire(net) == 2, "room for 5 takes 4, not 6"
    assert figures(net, "Syrup") == (14, 6, 0) and figures(net, "Crates") == (4, 0, 4)
    assert NestedNets.level(net, "Crates").room == 1
    await NetOperations.launch(net, "Bottle")
    assert figures(net, "Crates") == (8, 0, 0) and len(net.place("Orders").tokens) == 3
    assert handed == [
        (["order 0", "order 1"], AmountArc(arc_amount=6, level=Level(amount=14)), 2),
    ], "the function is handed the whole amount and the level as the firing leaves it"
    assert await fire(bottling(orders_waiting=1)) == 1


async def test_a_token_kept_by_its_place_s_minimum_or_with_no_room_lowers_times():
    def fills(order: list[str], syrup: AmountArc[int]) -> list[str]:
        return ["slip"] * len(order)

    net = build(Place("Orders", str, ["a"] * 9, minimum=6), Place("Slips", str, capacity=2), syrup(20),
                batch("Bottle", ORDER, take(3), Arcs.output("slip", "Slips"), function=fills))
    assert await fire(net) == 2 and figures(net, "Syrup") == (14, 0, 0)


async def test_tokens_put_with_none_taken_are_bounded_by_the_room_and_asked_of_nothing_for_each_time():
    def slips(syrup: AmountArc[int], firing: FiringInfo) -> list[str]:
        assert firing.times is not None
        return ["slip"] * (2 * firing.times)

    net = build(syrup(10**9), Place("Slips", str, ["old"], capacity=8),
                batch("Bottle", take(1), Arcs.output("slip", "Slips", count=2), function=slips))
    assert await fire(net) == 3 and len(net.place("Slips").tokens) == 7
    assert degree(net) == (False, 0) and held_back(net) == HeldBack(limit="room", arc="slip", place="Slips")


@pytest.mark.parametrize("declared, times", [
    ({"batch_at_most": 4}, 4), ({"batch_at_least": 5}, 5), ({"batch_at_least": 5, "batch_at_most": 5}, 5),
    ({"batch_at_least": 6}, None),
])
async def test_the_least_and_the_most_of_the_batch_bound_it(declared, times):
    net = build(syrup(5), batch("Bottle", take(1), **declared))
    if times is not None:
        assert await fire(net) == times
        return
    assert degree(net) == (False, 0)
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(net, "Bottle")
    assert refused.value.why == (
        "place 'Syrup' keeps 0 and holds 5, so 5 may be taken and not the 6 of input arc 'syrup'"
    ), "the amounts of a firing of the least"
    assert held_back(net) == HeldBack(limit="minimum", arc="syrup", place="Syrup", asked=6, had=5)


async def test_a_batch_below_its_least_is_held_back_by_the_room_with_the_amount_of_the_least():
    net = bottling(batch_at_least=3)
    assert degree(net) == (False, 0)
    assert held_back(net) == HeldBack(limit="room", arc="crate", place="Crates", asked=6, had=5)
    assert held_back(bottling(orders_waiting=2, batch_at_least=3)) is None, "too few orders hold it back, and no limit"


async def test_of_an_amount_and_tokens_that_both_hold_back_the_least_a_minimum_is_told_before_room():
    net = build(Place("Orders", str, ["a"] * 9, minimum=7), syrup(20), QuantitativePlace("Crates", "whole", 4, capacity=9),
                batch("Bottle", ORDER, take(3), put(2), function=bottling().transitions[0].function, batch_at_least=3))
    found = held_back(net)
    assert found is not None and (found.limit, found.place) == ("minimum", "Orders")


# --- what acts once ---


async def test_a_read_holds_once_and_a_take_leaves_it_after_every_time():
    net = build(syrup(10, minimum=1), waiting("Bottle", take(2), Arcs.read("gauge", "Syrup", amount=5)))
    assert await fire(net) == 2
    assert NestedNets.level(net, "Syrup") == Level(amount=6, out=4, minimum=1, reading=5, available=1)
    assert degree(net) == (False, 0), "a third time would leave 4"


async def test_an_inhibitor_is_judged_once_before_any_time_puts():
    net = build(syrup(20), QuantitativePlace("Crates", "whole", 3, capacity=100),
                batch("Bottle", take(1), put(2), Arcs.inhibit("full", "Crates", amount=4)))
    assert await fire(net) == 20 and figures(net, "Crates") == (43, 0, 0)
    net = build(syrup(20), QuantitativePlace("Crates", "whole", 4), batch(
        "Bottle", take(1), put(2), Arcs.inhibit("full", "Crates", amount=4),
    ))
    assert degree(net) == (False, 0) and held_back(net) is None


async def test_a_survey_hands_what_every_time_leaves_and_its_least_limits_times():
    handed = []

    def look(syrup: AmountArc[int], rest: AmountArc[int]) -> None:
        handed.append((syrup.arc_amount, rest.arc_amount, rest.level.amount))

    rest = Arcs.read("rest", "Syrup", amount="all", at_least=15)
    net = build(syrup(20), batch("Bottle", take(3), rest, function=look))
    assert await fire(net) == 1 and handed == [(3, 17, 17)]
    assert degree(net) == (False, 0) and held_back(net) is None, "a survey not met is no limit"
    net = build(syrup(20), batch("Bottle", take(3), Arcs.read("rest", "Syrup", amount="all"), function=look))
    assert await fire(net) == 6 and handed[-1] == (18, 2, 2)


async def test_a_priority_function_is_handed_the_first_time_s_amount_and_a_survey_as_the_firing_reads_it():
    asked = []

    def urgent(syrup: AmountArc[int], rest: AmountArc[int]) -> int:
        asked.append((syrup.arc_amount, syrup.level.amount, rest.arc_amount))
        return 1

    net = build(syrup(20), batch("Bottle", take(3), Arcs.read("rest", "Syrup", amount="all"),
                                 priority=Priorities.function(urgent)))
    assert TransitionStatuses.of(net, "Bottle").priority == 1
    assert asked == [(3, 17, 2)]


# --- one firing ---


async def test_its_events_tell_the_whole_amounts_beside_its_times():
    net = bottling()
    await NetOperations.fire(net, "Bottle")
    launched, landed = net.drain_events()
    assert launched.times == 2 and [token.id for token in launched.tokens] == [1, 2]
    assert launched.amounts == (
        FiringAmount("syrup", "Syrup", "take", 6, Level(amount=14, out=6)),
        FiringAmount("crate", "Crates", "put", 4, Level(amount=4, coming=4, capacity=9)),
    )
    assert landed.amounts == (
        FiringAmount("syrup", "Syrup", "take", 6, Level(amount=14)),
        FiringAmount("crate", "Crates", "put", 4, Level(amount=8, capacity=9)),
    )


async def test_a_failure_gives_every_amount_back_and_every_try_moves_the_same():
    tried = []

    def spills(syrup: AmountArc[float], firing: FiringInfo) -> None:
        tried.append((syrup.arc_amount, firing.times))
        raise RuntimeError("the bottle broke")

    net = build(syrup(0.7, "real"), QuantitativePlace("Crates", "real", 0.0, capacity=9.0),
                batch("Bottle", take(0.1), put(0.2), function=spills, tries=2,
                      wait_between_tries=Timings.after(datetime.timedelta(0))))
    net.drain_events()
    await NetOperations.fire(net, "Bottle", wait=True)
    launched, *_, failed = net.drain_events()
    assert launched.times == 7 and [each.amount for each in failed.amounts] == [7 * 0.1, 7 * 0.2]
    assert tried == [(7 * 0.1, 7)] * 2
    assert figures(net, "Syrup") == (0.7, 0, 0) and figures(net, "Crates") == (0.0, 0, 0)


async def test_times_is_fixed_as_it_is_reserved():
    net = build(syrup(5), waiting("Bottle", take(2)), exposed=True)
    assert await fire(net) == 2
    NestedNets.add_amount(net, "Syrup", 10)
    await NetOperations.launch(net, "Bottle")
    assert figures(net, "Syrup") == (11, 0, 0)


async def test_a_batch_whose_whole_put_would_be_past_the_range_fires_the_times_that_are_not():
    net = build(syrup(1e9, "real"), batch("Bottle", take(1.0), put(1e300, "Syrup"), batch_at_most=10**9))
    assert await fire(net) == 179769313
    net = build(syrup(1e9, "real"), batch("Bottle", take(1.0), put(1e300, "Syrup"), batch_at_least=179769314, batch_at_most=10**9))
    assert degree(net) == (False, 0)
    told = held_back(net)
    assert told is not None and (told.limit, told.place) == ("room", "Syrup")


@pytest.mark.parametrize("arcs, limit, arc, had", [
    ([take(1e300)], "minimum", "syrup", 1e9),
    ([take(1, "Water"), put(1e300, "Syrup")], "room", "crate", END),
    ([take(1.0), put(1e300, "Syrup")], "room", "crate", END),
])
async def test_what_a_batch_asks_past_the_range_is_told_as_the_end_of_the_range(arcs, limit, arc, had):
    """The least times 1e300 is past the range, and no real number is an infinity."""
    net = build(
        syrup(1e9, "real"), QuantitativePlace("Water", "whole", 10**10),
        batch("Bottle", *arcs, batch_at_least=10**9, batch_at_most=10**9),
    )
    assert held_back(net) == HeldBack(limit=limit, arc=arc, place="Syrup", asked=END, had=had)
    with pytest.raises(ValueError) as refused:
        await NetOperations.fire(net, "Bottle")
    assert "1.7976931348623157e+308" in str(refused.value) and not {"inf", "nan"} & set(re.findall(r"\w+", str(refused.value)))


async def test_a_whole_amount_a_batch_asks_past_the_range_is_told_as_the_end_of_the_range():
    net = build(syrup(5), batch("Bottle", take(2**62), batch_at_least=4, batch_at_most=4))
    assert held_back(net) == HeldBack(limit="minimum", arc="syrup", place="Syrup", asked=2**63 - 1, had=5)


async def test_a_batch_whose_whole_put_would_be_past_64_bits_fires_the_times_that_are_not():
    net = build(syrup(0, minimum=-(2**63)), batch("Bottle", take(2**61), put(2**62, "Syrup"), batch_at_most=3))
    assert await fire(net) == 1 and figures(net, "Syrup") == (2**61, 0, 0)


@pytest.mark.parametrize("place, arcs, told, why", [
    (syrup(0, minimum=-(2**63)), [take(2**61), put(2**62, "Syrup")], ("room", "crate", TOP, TOP),
     "place 'Syrup' may hold at most 9223372036854775807, the end of the range of a whole number, and holds 0, so it has room "
     "for 9223372036854775807 and not for the whole put of output arc 'crate', which is past 9223372036854775807, the end of "
     "the range of a whole number"),
    (syrup(5), [take(1), put(2**62, "Syrup")], ("room", "crate", TOP, TOP - 5),
     "place 'Syrup' may hold at most 9223372036854775807, the end of the range of a whole number, and holds 5, so it has room "
     "for 9223372036854775802 and not for the whole put of output arc 'crate', which is past 9223372036854775807, the end of "
     "the range of a whole number"),
    (syrup(5), [take(2**62)], ("minimum", "syrup", TOP, 5),
     "place 'Syrup' keeps 0 and holds 5, so 5 may be taken and not the whole take of input arc 'syrup', which is past "
     "9223372036854775807, the end of the range of a whole number"),
    (syrup(1e9, "real"), [take(1.0), put(1e308, "Syrup")], ("room", "crate", END, END),
     "place 'Syrup' may hold at most 1.7976931348623157e+308, the end of the range of a real number, and holds 1000000000.0, so "
     "it has room for 1.7976931348623157e+308 and not for the whole put of output arc 'crate', which is past "
     "1.7976931348623157e+308, the end of the range of a real number"),
    (syrup(1e9, "real"), [take(1e308)], ("minimum", "syrup", END, 1e9),
     "place 'Syrup' keeps 0.0 and holds 1000000000.0, so 1000000000.0 may be taken and not the whole take of input arc "
     "'syrup', which is past 1.7976931348623157e+308, the end of the range of a real number"),
])
async def test_a_refusal_says_that_the_whole_amount_of_a_batch_is_past_the_range(place, arcs, told, why):
    limit, arc, asked, had = told
    net = build(place, batch("Bottle", *arcs, batch_at_least=2))
    assert held_back(net) == HeldBack(limit=limit, arc=arc, place="Syrup", asked=asked, had=had)
    with pytest.raises(ValueError) as refused:
        await NetOperations.fire(net, "Bottle")
    assert str(refused.value) == f"firing 'Bottle' by name is refused: transition 'Bottle' is not enabled: {why}"


@pytest.mark.parametrize("arcs, why", [
    ([take(TOP // 7)], "so 5 may be taken and not the 9223372036854775807 of input arc 'syrup'"),
    ([take(1, "Water"), put(TOP // 7, "Syrup")],
     "so it has room for 9223372036854775802 and not for the 9223372036854775807 of output arc 'crate'"),
])
async def test_a_whole_amount_that_is_the_end_of_the_range_itself_is_told_as_it_is(arcs, why):
    net = build(syrup(5), QuantitativePlace("Water", "whole", 7), batch("Bottle", *arcs, batch_at_least=7))
    with pytest.raises(ValueError, match=why):
        await NetOperations.fire(net, "Bottle")


async def test_what_rounding_would_carry_past_the_capacity_lands_at_it():
    net = build(syrup(10), QuantitativePlace("Crates", "real", 0.3, capacity=0.9), batch("Bottle", take(1), put(0.2)))
    assert 0.3 + 3 * 0.2 > 0.9, "the sum is a step past the capacity"
    assert await fire(net) == 3 and figures(net, "Crates") == (0.9, 0, 0)


async def test_at_a_full_place_given_back_what_is_taken_every_order_is_done():
    """What rounding leaves of 2 or 4 times is those times, so it holds none back."""
    def stir(order: list[str], syrup: AmountArc[float]) -> None:
        return None

    for waiting_orders in range(1, 6):
        net = build(orders(waiting_orders), syrup(2.1, "real", capacity=2.1), batch(
            "Bottle", ORDER, take(0.1), put(0.1, "Syrup"), function=stir,
        ))
        times = await fire(net)
        assert times == waiting_orders and figures(net, "Syrup")[0] == 2.1
        assert net.place("Orders").tokens == ()


async def test_where_rounding_lets_the_least_miss_and_more_times_fit_more_are_done():
    net = build(syrup(2.1, "real", capacity=2.1), batch("Stir", take(0.1), put(0.1, "Syrup"), batch_at_least=2))
    assert held_back(net, "Stir") is None
    assert await fire(net, "Stir") == 21 and figures(net, "Syrup") == (2.1, 0, 0)


async def test_a_batch_transition_with_no_transition_function_lands_within_the_call():
    net = build(syrup(20), QuantitativePlace("Crates", "whole", 0, capacity=9), batch("Bottle", take(3), put(2), function=None))
    assert await fire(net) == 4 and figures(net, "Syrup") == (8, 0, 0) and figures(net, "Crates") == (8, 0, 0)


async def test_its_enabling_degree_counts_batch_firings():
    net = build(syrup(20), batch("Bottle", take(3), batch_at_least=2, batch_at_most=2, auto_concurrency=9))
    assert degree(net) == (True, 3), "6, 6 and 6 of 20, and no fourth"
    net = build(syrup(20), batch("Bottle", take(3), batch_at_least=2, batch_at_most=4, auto_concurrency=9))
    assert degree(net) == (True, 2), "12, and then the 6 of 2 times"
    net = build(syrup(20), Place("Slips", str, capacity=3), batch(
        "Bottle", take(3), Arcs.output("slip", "Slips"), function=lambda syrup: ["slip"] * 2, batch_at_least=2, batch_at_most=2, auto_concurrency=9,
    ))
    assert degree(net) == (True, 1), "room for 3 slips, 2 of them kept for the first firing"


@pytest.mark.parametrize("waiting_orders, times", [(6, [6]), (5, [5]), (1, [])])
async def test_rounding_leaves_no_token_out_of_a_batch(waiting_orders, times):
    def stir(order: list[str], syrup: AmountArc[float]) -> None:
        return None

    net = build(orders(waiting_orders), syrup(4.7, "real", capacity=4.7), waiting(
        "Bottle", ORDER, take(0.1), put(0.1, "Syrup"), function=stir, batch_at_least=2,
    ))
    found, told = degree(net), []
    while degree(net)[1]:
        told.append(await fire(net))
    assert found == (bool(told), len(told)) and told == times


async def test_a_batch_whose_least_fits_but_for_what_others_read_waits():
    net = build(syrup(10), batch("Bottle", take(2), batch_at_least=3),
                single("Taste", Arcs.read("gauge", "Syrup", amount=5), waits_for_launch=True))
    await NetOperations.fire(net, "Taste")
    status = TransitionStatuses.of(net, "Bottle")
    assert (status.enabling.enabled, status.enabling.enabling_degree) == (True, 0) and status.held_back is None
    with pytest.raises(AmountBeingReadError) as refused:
        await NetOperations.fire(net, "Bottle")
    assert (refused.value.amount, refused.value.reading) == (6, 5)
    await NetOperations.launch(net, "Taste")
    assert await fire(net) == 5
    net = build(syrup(10), batch("Bottle", take(2)),
                single("Taste", Arcs.read("gauge", "Syrup", amount=5), waits_for_launch=True))
    await NetOperations.fire(net, "Taste")
    assert await fire(net) == 2, "it takes what may be taken now, and does not wait for more"


async def test_its_delay_counts_from_when_its_least_first_fits():
    net = build(syrup(4), batch("Bottle", take(1), batch_at_least=6, timing=Timings.after(5 * SECOND)),
                clock=Clock.simulated(START), exposed=True)
    NetOperations.advance(net, by=10 * SECOND)
    assert TransitionStatuses.of(net, "Bottle").enabled_since is None
    NestedNets.add_amount(net, "Syrup", 2)
    status = TransitionStatuses.of(net, "Bottle")
    assert status.enabling.enabled and status.due == START + 15 * SECOND and not status.firable


# --- what it costs ---


@pytest.mark.parametrize("kind", ["whole", "real"])
async def test_a_large_batch_costs_the_library_what_a_small_one_does(kind, monkeypatch):
    fits, asked = BatchAmounts.fits, []
    monkeypatch.setattr(BatchAmounts, "fits", staticmethod(lambda place, times: (asked.append(times), fits(place, times))[1]))
    counted = []
    for present in (10, 10**6, 10**9):
        net = build(syrup(present, kind), QuantitativePlace("Crates", kind, 0, capacity=10**10), batch("Bottle", take(1), put(2)))
        KeptAnswers.check(net, False)
        asked.clear()
        with library_calls() as calls:
            await NetOperations.fire(net, "Bottle")
        assert net.drain_events()[0].times == present
        counted.append((calls.calls, len(asked)))
    assert len(set(counted)) == 1, counted
    assert 0 < counted[0][1] <= 12, "a few reckonings of the whole firing, and none for each time"


async def test_results_beside_an_amount_are_given_as_lists():
    def pours(syrup: AmountArc[int], firing: FiringInfo) -> Results:
        return Results(slip=["slip"] * (firing.times or 0))

    net = build(syrup(3), Place("Slips", str), QuantitativePlace("Crates", "whole"),
                batch("Bottle", take(1), put(1), Arcs.output("slip", "Slips"), function=pours))
    assert await fire(net) == 3 and len(net.place("Slips").tokens) == 3 and figures(net, "Crates") == (3, 0, 0)
