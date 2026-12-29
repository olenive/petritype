"""The smallest case of each of a number of statements of ``rules/`` that a review found no test
for, each test naming the rule it holds."""

import asyncio
import datetime
import threading
from typing import Any

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Clock, Firing, FiringCounts, Guards, HeldByFiringError, Level, ManualTime, Net, NestedNets,
    NetJson, NetOperations, PassOn, Place, QuantitativePlace, Results, Shared, ThreadLimits, Timings,
    Transition, TransitionStatuses,
)
from saved_form_helpers import saved_form

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
HOUR = datetime.timedelta(hours=1)
AT_ONCE = Timings.after(0 * SECOND)


def breaks(x: Any) -> Any:
    raise ValueError("it broke")


def done(firing: Any) -> Any:
    """The outcome of a firing that has ended."""
    assert firing is not None and firing.outcome is not None
    return firing.outcome


def between_tries(*places: Any, clock: Any = None) -> Net:
    """A net whose ``Charge`` fails its first try, and is tried again an hour later."""
    return NetOperations.build([
        Place("Orders", int, [7], port=True), Place("Paid", int), *places,
        Transition("Charge", breaks, inputs=[Arcs.take("x", "Orders")], outputs=[Arcs.output("y", "Paid")], inline=True,
                   tries=2, wait_between_tries=Timings.after(HOUR)),
    ], clock=clock or Clock.simulated(NINE))


# --- amounts --------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_put_equal_to_a_take_made_before_a_set_is_added_to_the_number_set():
    """``quantitative-places.md`` 24: the take is no longer in the number, so the landing adds the put."""
    def net() -> Net:
        return NetOperations.build([
            QuantitativePlace("Vat", "real", 5.0),
            Transition("Stir", lambda: None, inputs=[Arcs.take("out", "Vat", amount=2.5)],
                       outputs=[Arcs.output("back", "Vat", amount=2.5)], inline=True, waits_for_launch=True),
        ], exposed=True)

    stirred = net()
    await NetOperations.fire(stirred, "Stir")
    NestedNets.set_amount(stirred, "Vat", 4.0)
    assert done(await NetOperations.launch(stirred, "Stir", wait=True)).landed
    assert NestedNets.level(stirred, "Vat").amount == 6.5
    unset = net()
    await NetOperations.fire(unset, "Stir")
    assert done(await NetOperations.launch(unset, "Stir", wait=True)).landed
    assert NestedNets.level(unset, "Vat").amount == 5.0, "with no set the two are equal and nothing changes"


@pytest.mark.asyncio
@pytest.mark.parametrize("least, lands", [(0.0, True), (0.5, False)])
async def test_an_arc_left_out_puts_an_amount_of_nothing_judged_by_its_least(least: float, lands: bool):
    """``in-python.md`` 6: left out of ``Results``, not given as ``None``."""
    net = NetOperations.build([
        Place("Orders", int, [1]), Place("Slips", str), QuantitativePlace("Vat", "real"),
        Transition("Mix", lambda order: Results(slip="made"), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("slip", "Slips"), Arcs.output("mix", "Vat", at_least=least, at_most=2.0)], inline=True),
    ])
    outcome = done(await NetOperations.fire(net, "Mix", wait=True))
    assert outcome.landed is lands
    if not lands:
        assert outcome.kind == "result" and "output arc 'mix'" in str(outcome.error) and "gave nothing" in str(outcome.error)
        assert (net.place("Orders").tokens, net.place("Slips").tokens) == ([1], [])


@pytest.mark.asyncio
async def test_an_amount_a_function_gives_that_changes_no_number_lands_where_it_meets_a_least_above_0():
    """``quantitative-places.md`` 8 and 38: judged by the arc's limits alone, whether or not it moves the number."""
    tiny = 5e-14  # half of the step between 1000.0 and the next float
    assert 1000.0 + tiny == 1000.0
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 1000.0, capacity=2000.0), QuantitativePlace("Well", "real", 2.0),
        Transition("Stir", lambda: Results(back=tiny), inputs=[Arcs.take("water", "Well", amount=1.0)],
                   outputs=[Arcs.output("back", "Vat", at_least=tiny / 2, at_most=1.0)], inline=True),
    ])
    assert done(await NetOperations.fire(net, "Stir", wait=True)).landed
    assert (NestedNets.level(net, "Vat").amount, NestedNets.level(net, "Well").amount) == (1000.0, 1.0)


# --- the clock ------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["put", "a firing's result"])
async def test_a_net_with_a_firing_between_tries_enters_no_tree_on_another_clock(way: str):
    """``time.md`` 1 and 7."""
    inner = between_tries()
    yard = NetOperations.build([
        Place("Dock", Net, nested=True, port=True), Place("Hand", int, [1]),
        Transition("Bring", lambda x: inner, inputs=[Arcs.take("x", "Hand")], outputs=[Arcs.output("y", "Dock")], inline=True),
    ], clock=Clock.simulated(NINE + HOUR))
    await NetOperations.fire(inner, "Charge")
    assert [each.firing for each in NetOperations.firings_between_tries(inner)] == [1]
    with pytest.raises(HeldByFiringError, match="between tries"):
        NetOperations.set_clock(inner, Clock.simulated(NINE + HOUR))
    if way == "put":
        with pytest.raises(HeldByFiringError, match="between tries"):
            NestedNets.put(yard, "Dock", [inner])
    else:
        outcome = done(await NetOperations.fire(yard, "Bring", wait=True))
        assert not outcome.landed and "between tries" in str(outcome.error)
    assert yard.place("Dock").tokens == [] and yard.place("Hand").tokens == [1]
    assert NetOperations.now(inner) == NINE and NetOperations.firings_between_tries(inner)


@pytest.mark.asyncio
async def test_a_doubling_wait_past_the_last_instant_a_clock_keeps_fails_the_firing():
    """``time.md`` 23: 4 s, then 8 s, which the clock does not keep."""
    begins = datetime.datetime(9999, 12, 31, 23, 59, 50, tzinfo=datetime.timezone.utc)
    net = NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", breaks, inputs=[Arcs.take("x", "Orders")], outputs=[Arcs.output("y", "Paid")], inline=True,
                   tries=9, wait_between_tries=Timings.doubling(4 * SECOND)),
    ], clock=Clock.simulated(begins))
    firing = await NetOperations.fire(net, "Charge")
    assert firing is not None and firing.between_tries
    NetOperations.advance(net, by=4 * SECOND)
    await NetOperations.catch_up(net)
    outcome = done(firing)
    assert not outcome.landed and outcome.kind == "net_function"
    assert "the last instant a net's clock keeps" in str(outcome.error.__cause__)
    assert net.place("Orders").tokens == [7] and FiringCounts.of_net(net).failed == 1


def test_a_timed_transition_enabled_before_and_after_a_whole_saved_form_is_loaded_keeps_its_wait():
    """``time.md`` 22 and 11: the load is one change."""
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Wait", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=True,
                   timing=Timings.after(10 * SECOND)),
    ], clock=Clock.simulated(NINE), params={"size": 1})

    def status() -> tuple[Any, Any]:
        told = TransitionStatuses.of(net, "Wait")
        return told.enabled_since, told.due

    NetOperations.advance(net, by=6 * SECOND)
    NetJson.load_into(net, saved_form(net, {"In": [2, 3]}, params={"size": 4}))
    assert net.place("In").tokens == [2, 3] and net.params["size"] == 4
    assert status() == (NINE, NINE + 10 * SECOND)
    NetJson.load_into(net, saved_form(net, {}))
    NetJson.load_into(net, saved_form(net, {"In": [2]}))
    assert status() == (NINE + 6 * SECOND, NINE + 16 * SECOND), "one that stopped being enabled starts over"


@pytest.mark.asyncio
async def test_a_timed_transition_due_first_that_waits_for_a_thread_keeps_one_due_later_back():
    """``enabling.md`` 14, as one whose token is in use does. ``Later`` needs no thread."""
    gate = threading.Event()

    def holds(x: int) -> int:
        assert gate.wait(5)
        return x

    def same(x: int) -> int:
        return x

    source = ManualTime(NINE)
    net = NetOperations.build([
        *(Place(name, int, [1]) for name in ("Busy In", "Later In", "Sooner In")), Place("Out", int),
        Transition("Busy", holds, inputs=[Arcs.take("x", "Busy In")], outputs=[Arcs.output("y", "Out")]),
        Transition("Later", same, inputs=[Arcs.take("x", "Later In")], outputs=[Arcs.output("y", "Out")], inline=True,
                   timing=Timings.after(7 * SECOND)),
        Transition("Sooner", same, inputs=[Arcs.take("x", "Sooner In")], outputs=[Arcs.output("y", "Out")],
                   timing=Timings.after(3 * SECOND)),
    ], clock=Clock.real(source))
    ThreadLimits.set(net, 1)
    try:
        busy = await NetOperations.fire(net, "Busy")
        assert busy is not None
        source.move_on(7 * SECOND)
        assert await NetOperations.fire(net) is None, "Sooner waits for a thread, and Later behind it"
        assert await NetOperations.step(net) == []
        gate.set()
        await NetOperations.wait(net, [busy])
        sooner = await NetOperations.fire(net, wait=True)
        assert sooner is not None and sooner.transition == "Sooner"
        later = await NetOperations.fire(net, wait=True)
        assert later is not None and later.transition == "Later"
    finally:
        gate.set()


# --- choosing ------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_batch_s_guard_is_handed_what_each_time_leaves_a_survey():
    """``firing.md`` 30 and 32: as Rust's ``a_guard_is_handed_what_each_time_leaves_a_survey``."""
    asked: list[list[int]] = []

    def more(rest: list[int]) -> bool:
        asked.append(list(rest))
        return len(rest) > 1

    handed: list[tuple[list[int], list[int]]] = []

    def pack(x: list[int], rest: list[int]) -> None:
        handed.append((x, rest))

    net = NetOperations.build([
        Place("Shelf", int, [0, 1, 2, 3]),
        Transition("Pack", pack, inputs=[Arcs.take("x", "Shelf", list_of=1), Arcs.read("rest", "Shelf", list_of="all")],
                   guard=Guards.function(more), batch=True, inline=True),
    ])
    asked.clear()
    TransitionStatuses.of(net, "Pack")
    firing = await NetOperations.fire(net, "Pack", wait=True)
    assert done(firing).landed
    assert asked[:3] == [[1, 2, 3], [2, 3], [3]]
    assert handed == [([0, 1], [2, 3])], "the function is handed what is left after every time"


@pytest.mark.asyncio
async def test_a_take_of_all_that_puts_back_more_than_the_room_is_not_cut_to_fewer_and_does_not_fire():
    """``places.md`` 11: the arc back sets no bound, and what the whole firing puts there must fit."""
    def turn(xs: list[int]) -> Results:
        return Results(back=[PassOn(x) for x in xs], extra=9)

    def ring(capacity: int) -> Net:
        return NetOperations.build([
            Place("Ring", int, [1, 2, 3], capacity=capacity),
            Transition("Turn", turn, inline=True,
                       inputs=[Arcs.take("xs", "Ring", list_of="all", at_least=1)],
                       outputs=[Arcs.output("back", "Ring", passes_on="xs"), Arcs.output("extra", "Ring")]),
        ])

    full = ring(3)
    assert not TransitionStatuses.of(full, "Turn").enabling.enabled
    assert await NetOperations.fire(full) is None
    assert full.place("Ring").tokens == [1, 2, 3]
    roomy = ring(4)
    assert done(await NetOperations.fire(roomy, "Turn", wait=True)).landed
    assert sorted(roomy.place("Ring").tokens) == [1, 2, 3, 9]


@pytest.mark.asyncio
async def test_a_token_the_engine_picks_for_a_read_stays_in_the_amount_a_binding_function_is_told():
    """``enabling.md`` 18: it is no candidate, and is present all the same."""
    handed: list[tuple[list[int], Level]] = []

    def every(xs: Candidates[int]) -> dict[str, list[int]]:
        handed.append((list(xs), xs.level))
        return {"xs": list(xs)}

    def clear(seen: int, xs: list[int]) -> None:
        return None

    net = NetOperations.build([
        Place("Stock", int, [1, 2, 3]),
        Transition("Clear", clear, inline=True, binding_function=BindingFunctions.function(every),
                   inputs=[Arcs.read("seen", "Stock"), Arcs.take("xs", "Stock", list_of="all")]),
    ])
    assert TransitionStatuses.of(net, "Clear").enabling.enabled
    candidates, level = handed[0]
    assert candidates == [2, 3]
    assert (level.amount, level.available, level.out) == (3, 3, 0)


# --- failures -------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_change_to_what_a_shared_value_holds_is_not_undone_by_a_failure():
    """``firing.md`` 11."""
    def spoils(log: Shared[list]) -> None:
        log.value.append("written")
        raise ValueError("it broke")

    held: list[str] = []
    net = NetOperations.build([
        Place("Logs", Shared[list], [Shared(held)]), Transition("Write", spoils, inputs=[Arcs.take("log", "Logs")], inline=True),
    ])
    assert not done(await NetOperations.fire(net, "Write", wait=True)).landed
    [back] = net.place("Logs").tokens
    assert back.value is held and held == ["written"]


@pytest.mark.asyncio
async def test_a_step_of_two_inline_firings_that_fail_ends_both_first_tries_and_then_tries_each_to_its_end():
    """``firing.md`` 27: the first, all its tries, and then the second."""
    told: list[tuple[str, str]] = []
    names = {"Launched": "launched", "TryLaunched": "try", "TryFailed": "failed try", "Failed": "failed", "Landed": "landed"}

    def note(event: Any, _path: Any, _net: Any) -> None:
        if type(event).__name__ in names:
            told.append((event.transition, names[type(event).__name__]))

    def one(x: int) -> int:
        raise ValueError("it broke")

    failing = dict(function=one, inline=True, tries=3, wait_between_tries=AT_ONCE)
    net = NetOperations.build([
        Place("In A", int, [1]), Place("In B", int, [1]), Place("Out", int),
        *(Transition(name, inputs=[Arcs.take("x", f"In {name}")], outputs=[Arcs.output("y", "Out")], **failing) for name in "AB"),
    ], clock=Clock.simulated(NINE))
    NetOperations.observe(net, note)
    await NetOperations.step(net)
    last = [("try",), ("failed try",), ("try",), ("failed",)]
    assert told == [
        ("A", "launched"), ("B", "launched"), ("A", "failed try"), ("B", "failed try"),
        *((name, what) for name in "AB" for (what,) in last),
    ]


# --- nets inside nets ------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_transition_function_may_not_remove_a_token_whose_net_has_a_firing_between_tries():
    """``nets-inside-nets.md`` 15, its sixth bullet."""
    def drop(hall: Net) -> PassOn:
        NestedNets.remove(hall, "Seats", hall.place("Seats").token_ids[0])
        return PassOn(hall)

    clock = Clock.simulated(NINE)
    work = between_tries()
    hall = NetOperations.build([Place("Seats", Net, [work], nested=True, port=True, stepping="passive")])
    net = NetOperations.build([
        Place("Dock", Net, [hall], nested=True, stepping="passive"),
        Transition("Drop", drop, inline=True, inputs=[Arcs.take("hall", "Dock", reaches=[Arcs.reach("Seats", removes=1)])],
                   outputs=[Arcs.output("hall", "Dock", passes_on="hall")]),
    ], clock=clock)
    await NetOperations.fire(work, "Charge")
    outcome = done(await NetOperations.fire(net, "Drop", wait=True))
    assert not outcome.landed and outcome.kind == "transition_function"
    refusal = outcome.error.__cause__
    assert isinstance(refusal, HeldByFiringError) and "between tries" in str(refusal)
    assert hall.place("Seats").tokens == [work] and NetOperations.firings_between_tries(work)
    await NetOperations.cancel_in_flight(work)
    assert done(await NetOperations.fire(net, "Drop", wait=True)).landed
    assert hall.place("Seats").tokens == []


@pytest.mark.asyncio
async def test_a_net_is_not_written_while_a_firing_between_tries_reads_its_token():
    """``nets-inside-nets.md`` 20."""
    inner = NetOperations.build([Place("Desk", int, port=True)], params={"size": 1})
    net = NetOperations.build([
        Place("Bays", Net, [inner], nested=True), Place("Seen", int),
        Transition("Look", breaks, inputs=[Arcs.read("x", "Bays")], outputs=[Arcs.output("y", "Seen")], inline=True, tries=2,
                   wait_between_tries=Timings.after(HOUR)),
    ], clock=Clock.simulated(NINE), exposed=True)
    firing = await NetOperations.fire(net, "Look")
    assert firing is not None and firing.between_tries and net.place("Bays").tokens == [inner]
    with pytest.raises(HeldByFiringError, match="firing 1 of transition 'Look' .* reads the token that carries the net"):
        NestedNets.put(inner, "Desk", [1])
    with pytest.raises(HeldByFiringError):
        NestedNets.set_param(inner, "size", 2)
    assert inner.place("Desk").tokens == [] and inner.params["size"] == 1
    await NetOperations.cancel(net, firing=firing.id)
    NestedNets.put(inner, "Desk", [1])
    assert inner.place("Desk").tokens == [1]


@pytest.mark.asyncio
async def test_an_async_transition_function_on_an_arc_that_cancels_what_is_reserved_and_one_that_reaches():
    """``firing.md`` 14 with ``nets-inside-nets.md`` 11 and ``arcs.md`` 3."""
    async def loads(ship: Net) -> PassOn:
        await asyncio.sleep(0)
        NestedNets.put(ship, "Desk", [5])
        return PassOn(ship)

    ship = NetOperations.build([
        Place("Desk", int, [1], port=True), Place("Out", int),
        Transition("Work", lambda x: x, inputs=[Arcs.take("x", "Desk")], outputs=[Arcs.output("y", "Out")], inline=True,
                   waits_for_launch=True),
    ])
    net = NetOperations.build([
        Place("Dock", Net, [ship], nested=True, stepping="passive"), Place("Sea", Net, nested=True, stepping="passive"),
        Transition("Sail", loads, inputs=[Arcs.take("ship", "Dock", cancels_reserved=True, reaches=[Arcs.reach("Desk", count=1)])],
                   outputs=[Arcs.output("ship", "Sea", passes_on="ship")]),
    ])
    reserved = await NetOperations.fire(ship, "Work")
    assert isinstance(reserved, Firing) and reserved.reserved
    assert done(await NetOperations.fire(net, "Sail", wait=True)).landed
    assert done(reserved).kind == "cancelled"
    assert net.place("Sea").tokens == [ship]
    assert ship.place("Desk").tokens == [1, 5], "the reservation's token back, and what the function put"
