"""A firing takes a fixed amount from a quantitative place at its first moment and puts one as it
lands (``Arcs.take(..., amount=...)``, ``Arcs.output(..., amount=...)``): what it holds meanwhile,
how the number changes once, and what a failure, a new try, an abandoned function, a write from
outside, a save and a copy meet (rules/quantitative-places.md)."""

import copy
import datetime
import pickle
import threading
from typing import Any, Optional

import pytest

from counting_calls import library_calls
from petritype import (
    Arcs, BelowMinimumError, BindingFunctions, Candidates, Clock, ExecutionMode, HeldByFiringError, Level, Net, NestedNets,
    NetOperations, NotEnabledError, Place, PlaceFullError, Port, QuantitativePlace, Results, RunContext, Runner, SubnetPlace,
    Timings, Transition, TransitionFailedError, TransitionStatuses,
)
from petritype.core.net_components import _QuantitativePlaces
from petritype.core.quantities import QuantityHolds

pytestmark = pytest.mark.asyncio

START = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)


def nothing() -> None:
    return None


def fails() -> None:
    raise RuntimeError("the pump is blocked")


def moves(name: str, take: Optional[tuple] = None, put: Optional[tuple] = None, function: Any = nothing, **declared: Any):
    """A transition that takes ``(place, amount)`` and puts ``(place, amount)``."""
    return Transition(
        name, function, **{"inline": True, **declared},
        inputs=[] if take is None else [Arcs.take("taken", take[0], amount=take[1])],
        outputs=[] if put is None else [Arcs.output("given", put[0], amount=put[1])],
    )


def waits(name: str, take: Optional[tuple] = None, put: Optional[tuple] = None, function: Any = nothing, **declared: Any):
    return moves(name, take, put, function, waits_for_launch=True, **{"auto_concurrency": 20, **declared})


def figures(net: Net, place: str) -> tuple:
    level = NestedNets.level(net, place)
    return level.amount, level.out, level.coming


def degree(net: Net, name: str) -> int:
    return TransitionStatuses.of(net, name).enabling.enabling_degree


async def fire(net: Net, name: str, times: int = 1) -> list:
    return [await NetOperations.fire(net, name) for _ in range(times)]


async def test_a_take_is_out_and_a_put_coming_until_the_firing_lands_once():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 10, minimum=2), QuantitativePlace("Tank", "whole", 1, capacity=9),
        waits("Pour", ("Vat", 3), ("Tank", 4)),
    ])
    assert degree(net, "Pour") == 2, "both the minimum and the capacity count each firing"
    await fire(net, "Pour")
    assert NestedNets.level(net, "Vat") == Level(amount=7, out=3, minimum=2)
    assert NestedNets.level(net, "Tank") == Level(amount=1, coming=4, capacity=9), "available, and room for 4 more"
    assert degree(net, "Pour") == 1
    await NetOperations.launch(net, "Pour")
    assert figures(net, "Vat") == (7, 0, 0) and figures(net, "Tank") == (5, 0, 0)
    await fire(net, "Pour")
    await NetOperations.launch(net, "Pour")
    assert figures(net, "Vat") == (4, 0, 0) and figures(net, "Tank") == (9, 0, 0)
    with pytest.raises(NotEnabledError):
        await fire(net, "Pour")


@pytest.mark.parametrize("kind, present, limits, amount, fits", [
    ("whole", 5, {"minimum": 2}, 3, True), ("whole", 5, {"minimum": 2}, 4, False),
    ("whole", 100, {"minimum": -500}, 600, True), ("whole", 100, {"minimum": -500}, 601, False),
    ("real", 0.3, {"minimum": 0.1}, 0.19999999999999998, True), ("real", 0.3, {"minimum": 0.1}, 0.2, True),
    ("real", 0.3, {"minimum": 0.1}, 0.200001, False), ("real", 0.3, {"minimum": 0.1, "relative_tolerance": 1e-5}, 0.200001, True),
    ("real", 1.0, {"absolute_tolerance": 0.25}, 1.25, True), ("real", 1.0, {"absolute_tolerance": 0.25}, 1.25001, False),
])
async def test_a_take_fits_up_to_what_is_available(kind, present, limits, amount, fits):
    net = NetOperations.build([QuantitativePlace("Vat", kind, present, **limits), moves("Take", ("Vat", amount))])
    assert TransitionStatuses.of(net, "Take").enabling.enabled is fits
    if not fits:
        with pytest.raises(NotEnabledError):
            await fire(net, "Take")
        assert figures(net, "Vat")[0] == present
        return
    await fire(net, "Take")
    assert figures(net, "Vat") == (limits.get("minimum", 0), 0, 0), "landed at the minimum, never past it"


@pytest.mark.parametrize("kind, present, limits, amount, fits", [
    ("whole", 5, {"capacity": 8}, 3, True), ("whole", 5, {"capacity": 8}, 4, False),
    ("whole", 2**63 - 3, {}, 2, True), ("whole", 2**63 - 3, {}, 3, False),
    ("real", 0.3, {"capacity": 0.9}, 0.6000000000000001, True), ("real", 0.3, {"capacity": 0.9}, 0.600001, False),
    ("real", 0.9, {"capacity": 1.0}, 0.1, True), ("real", 0.9, {"capacity": 1.0, "relative_tolerance": 1e-5}, 0.100001, True),
    ("real", 1.0, {"capacity": 2.0, "absolute_tolerance": 0.25}, 1.25, True),
    ("real", 1.0, {"capacity": 2.0, "absolute_tolerance": 0.25}, 1.25001, False),
])
async def test_a_put_fits_up_to_the_room(kind, present, limits, amount, fits):
    net = NetOperations.build([QuantitativePlace("Tank", kind, present, **limits), moves("Put", put=("Tank", amount))])
    assert TransitionStatuses.of(net, "Put").enabling.enabled is fits
    if fits:
        await fire(net, "Put")
        assert figures(net, "Tank") == (limits.get("capacity", 2**63 - 1), 0, 0), "landed at the capacity, never past it"


async def test_a_take_and_a_put_at_one_place_reserve_the_larger_and_land_as_one_change():
    net = NetOperations.build([QuantitativePlace("Mix", "whole", 5, capacity=6), waits("Stir", ("Mix", 3), ("Mix", 4))])
    await fire(net, "Stir")
    assert figures(net, "Mix") == (2, 3, 1)
    assert degree(net, "Stir") == 0
    await NetOperations.launch(net, "Stir")
    assert figures(net, "Mix") == (6, 0, 0)
    full = NetOperations.build([QuantitativePlace("Mix", "whole", 5, capacity=5), moves("Turn", ("Mix", 3), ("Mix", 3))])
    await fire(full, "Turn", 2)
    assert figures(full, "Mix") == (5, 0, 0), "what it takes makes room for what it puts"


async def test_a_failure_leaves_the_number_exactly_as_it_was():
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 0.3), QuantitativePlace("Tank", "real", 0.1, capacity=1.0),
        moves("Pour", ("Vat", 0.1), ("Tank", 0.2), fails),
    ])
    firing, = await fire(net, "Pour")
    assert firing.outcome.kind == "transition_function"
    assert figures(net, "Vat") == (0.3, 0.0, 0.0) and figures(net, "Tank") == (0.1, 0.0, 0.0)


async def test_a_result_that_cannot_be_placed_fails_the_firing_and_gives_the_amounts_back():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5), QuantitativePlace("Tank", "whole"),
        moves("Pour", ("Vat", 2), ("Tank", 2), lambda: 7),
    ])
    firing, = await fire(net, "Pour")
    assert firing.outcome.kind == "result"
    assert "its output arcs put fixed amounts" in str(firing.outcome.error)
    assert figures(net, "Vat") == (5, 0, 0) and figures(net, "Tank") == (0, 0, 0)


async def test_a_transition_function_gives_no_result_along_an_arc_of_an_amount():
    net = NetOperations.build([
        QuantitativePlace("Tank", "whole"), Place("Slips", str), Transition(
            "Pour", lambda: Results(slip="done", given=2), inline=True,
            outputs=[Arcs.output("slip", "Slips"), Arcs.output("given", "Tank", amount=2)],
        ),
    ])
    firing, = await fire(net, "Pour")
    assert "names output arc 'given', which puts the fixed amount 2 at place 'Tank'" in str(firing.outcome.error)
    assert list(net.place("Slips").tokens) == [] and figures(net, "Tank") == (0, 0, 0)


async def test_tokens_and_amounts_move_in_one_firing_or_not_at_all():
    net = NetOperations.build([
        Place("Orders", str, ["ale", "stout", "mild"]), Place("Served", str, capacity=2),
        QuantitativePlace("Keg", "real", 1.25),
        Transition("Serve", lambda order: order, inline=True, auto_concurrency=9,
                   inputs=[Arcs.take("order", "Orders"), Arcs.take("beer", "Keg", amount=0.5)],
                   outputs=[Arcs.output("served", "Served")]),
    ])
    assert degree(net, "Serve") == 2
    summary = await Runner.run(RunContext(net=net))
    assert summary.quiesced
    assert list(net.place("Orders").tokens) == ["mild"] and list(net.place("Served").tokens) == ["ale", "stout"]
    assert figures(net, "Keg") == (0.25, 0.0, 0.0)


async def test_every_try_keeps_the_amounts_while_the_place_changes():
    tries: list[int] = []

    def pump() -> None:
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("the pump is blocked")

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5), QuantitativePlace("Tank", "whole", capacity=9),
        moves("Pour", ("Vat", 4), ("Tank", 6), pump, tries=3, wait_between_tries=Timings.after(datetime.timedelta(seconds=9))),
    ], clock=Clock.simulated(START, rate=0), exposed=True)
    await fire(net, "Pour")
    assert figures(net, "Vat") == (1, 4, 0) and figures(net, "Tank") == (0, 0, 6), "held between tries"
    NestedNets.add_amount(net, "Vat", 10)
    NestedNets.remove_amount(net, "Vat", 8)
    with pytest.raises(PlaceFullError, match="has a capacity of 9 and holds 0, with 0 out and 6 coming by firings"):
        NestedNets.add_amount(net, "Tank", 4)
    for _ in range(2):
        NetOperations.advance(net)
        await NetOperations.catch_up(net)
    assert len(tries) == 3
    assert figures(net, "Vat") == (3, 0, 0) and figures(net, "Tank") == (6, 0, 0)


async def test_what_an_abandoned_function_s_firing_took_is_free_at_once():
    gate, begun = threading.Event(), threading.Event()

    def pump() -> None:
        begun.set()
        assert gate.wait(30)

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 5), QuantitativePlace("Tank", "whole", capacity=9),
        moves("Pour", ("Vat", 4), ("Tank", 6), pump, inline=False), moves("Drain", ("Vat", 5)),
    ], exposed=True)
    try:
        await fire(net, "Pour")
        assert figures(net, "Vat") == (1, 4, 0)
        begun.wait(30)
        ended = await NetOperations.cancel_in_flight(net)
        assert [each.outcome.kind for each in ended] == ["cancelled"]
        assert figures(net, "Vat") == (5, 0, 0) and figures(net, "Tank") == (0, 0, 0), "free while it runs on"
        NestedNets.remove_amount(net, "Vat", 5)
        NestedNets.add_amount(net, "Tank", 9)
    finally:
        gate.set()
    await NetOperations.until_returned(net)
    await NetOperations.catch_up(net)
    assert figures(net, "Vat") == (0, 0, 0) and figures(net, "Tank") == (9, 0, 0), "its return changes nothing"


async def tank() -> Net:
    net = NetOperations.build([
        QuantitativePlace("Tank", "real", 6.0, minimum=1.0, capacity=10.0),
        waits("Drain", ("Tank", 2.5)), waits("Fill", put=("Tank", 3.0)),
    ], exposed=True)
    await fire(net, "Drain")
    await fire(net, "Fill")
    return net


@pytest.mark.parametrize("ends", ["lands", "is cancelled"])
async def test_a_set_while_firings_are_under_way_leaves_what_they_took_out_beside_it(ends):
    net = await tank()
    level = NestedNets.level(net, "Tank")
    assert (level.amount, level.out, level.coming, level.room) == (3.5, 2.5, 3.0, 1.0)
    with pytest.raises(PlaceFullError):
        NestedNets.set_amount(net, "Tank", 5.0)
    with pytest.raises(BelowMinimumError):
        NestedNets.set_amount(net, "Tank", 0.5)
    NestedNets.set_amount(net, "Tank", 4.0)
    assert figures(net, "Tank") == (4.0, 2.5, 3.0) and NestedNets.level(net, "Tank").room == 0.5
    assert net.export_marking() == {"Tank": 6.5}, "a save writes what was taken back in"
    if ends == "lands":
        await NetOperations.launch(net, "Drain")
        assert figures(net, "Tank") == (4.0, 0.0, 3.0), "what it took is no longer in the number"
        await NetOperations.launch(net, "Fill")
        assert figures(net, "Tank") == (7.0, 0.0, 0.0)
    else:
        await NetOperations.cancel(net, "Drain")
        assert figures(net, "Tank") == (6.5, 0.0, 3.0)
        await NetOperations.launch(net, "Fill")
        assert figures(net, "Tank") == (9.5, 0.0, 0.0)


@pytest.mark.parametrize("copied", [
    lambda net: copy.deepcopy(net), lambda net: NestedNets.duplicate(net), lambda net: pickle.loads(pickle.dumps(net)),
], ids=["deepcopy", "duplicate", "pickle"])
async def test_a_copy_and_a_save_have_the_number_as_if_no_firing_were_under_way(copied):
    net = await tank()
    assert net.export_marking() == {"Tank": 6.0}
    other = copied(net)
    assert figures(other, "Tank") == (6.0, 0.0, 0.0)
    await fire(other, "Drain")
    assert figures(other, "Tank") == (3.5, 2.5, 0.0) and figures(net, "Tank") == (3.5, 2.5, 3.0)


async def test_a_load_is_refused_while_a_firing_holds_an_amount_and_replaces_it_after():
    net = await tank()
    with pytest.raises(HeldByFiringError):
        net.import_marking({"Tank": 2.0})
    assert figures(net, "Tank") == (3.5, 2.5, 3.0)
    await NetOperations.cancel(net, "Drain")
    await NetOperations.cancel(net, "Fill")
    net.import_marking({"Tank": 2.0})
    assert figures(net, "Tank") == (2.0, 0.0, 0.0)


async def test_ten_takes_of_a_tenth_at_once_land_one_after_another():
    net = NetOperations.build([QuantitativePlace("Vat", "real", 1.0), waits("Sip", ("Vat", 0.1))])
    await fire(net, "Sip", 10)
    assert figures(net, "Vat")[:2] == (1.1102230246251565e-16, 0.9999999999999999)
    for _ in range(10):
        await NetOperations.launch(net, "Sip")
    assert figures(net, "Vat")[0] == 0.0


@pytest.mark.parametrize("order, amount, room, enabled", [
    (("A", "B", "C"), 0.6, 0.4, True), (("C", "B", "A"), 0.6000000000000001, 0.3999999999999999, True),
])
async def test_the_order_firings_land_in_may_change_a_real_by_a_step_and_not_what_fits(order, amount, room, enabled):
    net = NetOperations.build([
        QuantitativePlace("Vessel", "real", capacity=1.0),
        *(waits(name, put=("Vessel", put)) for name, put in (("A", 0.3), ("B", 0.2), ("C", 0.1))),
        moves("Top Up", put=("Vessel", 0.4)),
    ])
    for name in ("A", "B", "C"):
        await fire(net, name)
    level = NestedNets.level(net, "Vessel")
    assert (level.coming, level.room) == (0.6, 0.4)
    for name in order:
        await NetOperations.launch(net, name)
    level = NestedNets.level(net, "Vessel")
    assert (level.amount, level.room) == (amount, room)
    assert TransitionStatuses.of(net, "Top Up").enabling.enabled is enabled


async def test_a_landing_lifts_to_the_minimum_only_a_place_its_firing_took_from():
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 0.7, minimum=0.1), QuantitativePlace("Low", "real", 0.25, minimum=1.0),
        moves("Move", ("Vat", 0.6), ("Low", 0.25)),
    ])
    await fire(net, "Move")
    assert figures(net, "Vat")[0] == 0.1, "0.7 less 0.6 is a step below"
    assert figures(net, "Low")[0] == 0.5


async def test_a_change_of_the_number_marks_the_transitions_on_the_place():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 1), QuantitativePlace("Tank", "whole", capacity=5), moves("Pour", ("Vat", 2), ("Tank", 3)),
    ], exposed=True)

    def enabled() -> bool:
        return TransitionStatuses.of(net, "Pour").enabling.enabled

    assert not enabled()
    NestedNets.add_amount(net, "Vat", 1)
    assert enabled()
    NestedNets.add_amount(net, "Tank", 3)
    assert not enabled()
    NestedNets.set_amount(net, "Tank", 2)
    assert enabled()


async def test_what_a_firing_holds_marks_the_transitions_on_the_place_as_it_starts_and_as_it_ends():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 3), QuantitativePlace("Tank", "whole", 1, capacity=5),
        waits("Pour", ("Vat", 2), ("Tank", 3)), moves("Drain", ("Vat", 2)), moves("Fill", put=("Tank", 2)),
    ])

    def enabled() -> list[bool]:
        return [TransitionStatuses.of(net, name).enabling.enabled for name in ("Drain", "Fill")]

    assert enabled() == [True, True]
    await fire(net, "Pour")
    assert enabled() == [False, False]
    await NetOperations.cancel(net, "Pour")
    assert enabled() == [True, True]


async def test_a_delay_counts_while_the_amounts_fit_and_starts_over_once_they_have_not():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 1), moves("Pour", ("Vat", 2), timing=Timings.after(datetime.timedelta(seconds=9))),
    ], clock=Clock.simulated(START, rate=0), exposed=True)
    assert NetOperations.next_due(net) is None
    NestedNets.add_amount(net, "Vat", 1)
    assert NetOperations.next_due(net) == START + datetime.timedelta(seconds=9)
    NetOperations.advance(net, by=datetime.timedelta(seconds=5))
    NestedNets.remove_amount(net, "Vat", 1)
    assert NetOperations.next_due(net) is None
    NestedNets.add_amount(net, "Vat", 1)
    assert NetOperations.next_due(net) == START + datetime.timedelta(seconds=14)


async def test_an_amount_put_through_a_port_enables_the_subnet_s_own_transition():
    cellar = NetOperations.build([QuantitativePlace("Keg", "whole", 1, port=True), moves("Leak", ("Keg", 2))])
    net = NetOperations.build([SubnetPlace("Cellar", cellar)], exposed=True)
    assert not TransitionStatuses.of(cellar, "Leak").enabling.enabled
    NestedNets.add_amount(net, Port("Cellar", "Keg"), 1)
    assert TransitionStatuses.of(cellar, "Leak").enabling.enabled


async def test_an_amount_in_a_subnet_is_moved_by_the_subnet_s_own_transitions_also_at_a_port():
    cellar = NetOperations.build([QuantitativePlace("Keg", "whole", 5, port=True), moves("Leak", ("Keg", 2))])
    net = NetOperations.build([SubnetPlace("Cellar", cellar)])
    while await NetOperations.step(net, wait=True):
        pass
    await Runner.run(RunContext(net=net))
    assert figures(cellar, "Keg") == (1, 0, 0)


@pytest.mark.parametrize("mode", list(ExecutionMode))
async def test_a_run_moves_all_that_fits(mode):
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 100), QuantitativePlace("Tank", "whole", capacity=60),
        moves("Pour", ("Vat", 7), ("Tank", 7), auto_concurrency=3, inline=False),
    ])
    summary = await Runner.run(RunContext(net=net, mode=mode))
    assert summary.quiesced and summary.counts.landed == 8
    assert figures(net, "Vat") == (44, 0, 0) and figures(net, "Tank") == (56, 0, 0)


async def test_a_binding_function_of_tokens_works_beside_a_fixed_amount():
    def two(parcels: Candidates[int]) -> Optional[dict[str, list[int]]]:
        return {"parcels": list(parcels[:2])} if parcels else None

    def send(parcels: list[int]) -> list[int]:
        return parcels

    net = NetOperations.build([
        Place("Parcels", int, [1, 2, 3, 4, 5]), Place("Sent", int), QuantitativePlace("Fuel", "real", 1.0),
        Transition("Send", send, inline=True, binding_function=BindingFunctions.function(two),
                   inputs=[Arcs.take("parcels", "Parcels", list_of="all"), Arcs.take("fuel", "Fuel", amount=0.5)],
                   outputs=[Arcs.output("sent", "Sent", at_least=0, at_most="any")]),
    ])
    await Runner.run(RunContext(net=net))
    assert list(net.place("Sent").tokens) == [1, 2, 3, 4] and figures(net, "Fuel") == (0.0, 0.0, 0.0)


async def test_the_error_of_a_failed_run_has_the_tokens_taken():
    net = NetOperations.build([
        Place("Orders", str, ["ale"]), QuantitativePlace("Keg", "whole", 3),
        Transition("Serve", lambda order: fails(), inline=True,
                   inputs=[Arcs.take("order", "Orders"), Arcs.take("beer", "Keg", amount=1)]),
    ])
    with pytest.raises(TransitionFailedError) as failed:
        await Runner.run(RunContext(net=net))
    assert failed.value.consumed == {"order": "ale"} and figures(net, "Keg") == (3, 0, 0)


async def test_what_firings_hold_is_added_up_once_for_each_change_and_always_as_afresh():
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 1.0), waits("Sip", ("Vat", 0.1)), waits("Fill", put=("Vat", 0.3)),
    ], exposed=True)
    place: Any = net.place_named("Vat")

    def as_afresh() -> None:
        kept = _QuantitativePlaces.totals(place)
        assert kept == QuantityHolds.totals("real", [hold for _, hold in sorted(place._holds.items())])
        assert _QuantitativePlaces.totals(place) is kept, "asked again, it is not added up again"
        one_by_one = QuantityHolds.totals("real", [])
        for _, hold in sorted(place._holds.items()):
            one_by_one = QuantityHolds.and_one_more(one_by_one, hold)
        assert one_by_one == kept

    for name in ("Sip", "Fill", "Sip", "Sip"):
        await fire(net, name)
        assert place._totals is not None, "a firing that comes last is added to what was kept"
        as_afresh()
    NestedNets.set_amount(net, "Vat", 0.2)
    as_afresh()
    await fire(net, "Sip")
    await NetOperations.launch(net, "Sip")
    as_afresh()
    await NetOperations.cancel(net, "Fill")
    as_afresh()


@pytest.mark.counts_calls
async def test_a_firing_among_many_nets_makes_the_calls_it_makes_among_few():
    async def calls(size: int, at: int) -> int:
        net = NetOperations.build([Place("Vats", Net, [
            NetOperations.build([QuantitativePlace("Vat", "real", 9.0, port=True), moves("Turn", ("Vat", 1.0), ("Vat", 1.0))])
            for _ in range(size)
        ], nested=True, stepping="passive")], exposed=True)
        inner = net.place("Vats").tokens[at]
        await fire(inner, "Turn")
        with library_calls() as count:
            await NetOperations.fire(inner, "Turn")
        return count.calls

    few = await calls(3, 1)
    assert [await calls(300, at) for at in (0, 150, 299)] == [few] * 3

