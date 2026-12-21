"""A batch firing: one firing of a transition that declares ``batch`` does its
transition several times, its ``times``.

``times`` is how many times the search for a binding finds one, each made with
what the earlier times take set aside and their room reserved, up to the most:
so it counts tokens, filters, the guard, tokens in use, each place's minimum and
the room at each output place. A batch transition whose ``times`` would be below
its least is not enabled, and a refusal to fire it names the place and the limit
that stopped the count. ``times`` is reckoned at the firing's first moment and
fixed from then. The firing is one firing: one call of its transition function,
handed a list of ``times`` times each taking arc's weight in the order of the
times, and what one firing reads; its output arcs' numbers are for one time. Its
enabling degree counts batch firings.

The net is ``Chemistry``: ``React`` takes ``h`` 2 from ``H2`` (a list of 2) and
``o`` 1 from ``O2`` (a list of 1) and puts ``w`` 2 into ``Water``, of capacity
10. Clocks stand still or are moved by hand, and transition functions wait on
events, so no test sleeps."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, Clock, Enabling, Filters, FiringInfo, Guards, Net, NetOperations, NotEnabledError,
    PassOn, Place, PlaceLimits, Results, Timings, TokensBeingReadError, Transition, TransitionStatuses,
)
from petritype.core.events import Launched, Reserved
from petritype.core.net_components import NestedNets

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)


def react(h: list[str], o: list[str]) -> list[str]:
    """Two waters for each time: one oxygen is taken each time."""
    return ["w"] * (2 * len(o))


def chemistry(
    function: Callable[..., Any] = react, *, h2: int = 100, o2: Any = 3, water: int = 6, minimum: int = 0,
    capacity: Optional[int] = 10, enzyme: int = 2, oxygen_filter: Any = None, inputs: tuple = (),
    outputs: tuple = (), extra: tuple = (), **declared: Any,
) -> Net:
    """``Chemistry``: ``H2`` with ``h2`` tokens, keeping ``minimum``; ``O2`` with
    ``o2`` tokens, a number of ``"o"`` or the tokens themselves; ``Water`` holding
    ``water`` of ``capacity``; ``Enzyme`` with ``enzyme``; and ``React``, a batch
    transition, its arc from ``O2`` with ``oxygen_filter``, with ``inputs`` and
    ``outputs`` beside its own arcs and ``declared`` beside ``batch``."""
    oxygen = ["o"] * o2 if isinstance(o2, int) else list(o2)
    return NetOperations.build([
        Place("H2", str, ["h"] * h2, minimum=minimum),
        Place("O2", str, oxygen),
        Place("Water", str, ["w"] * water, capacity=capacity),
        Place("Enzyme", str, [f"e{n}" for n in range(1, enzyme + 1)]),
        Transition(
            "React", function,
            inputs=[Arcs.take("h", "H2", list_of=2), Arcs.take("o", "O2", list_of=1, filter=oxygen_filter), *inputs],
            outputs=[Arcs.output("w", "Water", count=2), *outputs],
            **{"batch": True, **declared},
        ),
        *extra,
    ], clock=Clock.simulated(NINE), record_events=True, exposed=True)


def held(net: Net) -> dict[str, int]:
    return {place: len(net.place(place).tokens) for place in ("H2", "O2", "Water")}


def told(net: Net) -> list[Optional[int]]:
    """The ``times`` each firing's first moment told."""
    return [event.times for event in net.drain_events() if isinstance(event, (Launched, Reserved)) and event.tokens]


def fire(net: Net, transition: str = "React") -> Any:
    firing = asyncio.run(NetOperations.fire(net, transition, wait=True))
    assert firing is not None
    return firing


def enabling(net: Net, transition: str = "React") -> Enabling:
    return TransitionStatuses.of(net, transition).enabling


# --- examples 1 to 5: how many times ---------------------------------------------------------------


def test_one_firing_takes_and_puts_what_its_times_would_and_calls_its_function_once():
    calls: list[tuple[int, int]] = []

    def counted(h: list[str], o: list[str]) -> list[str]:
        calls.append((len(h), len(o)))
        return react(h, o)

    net = chemistry(counted)
    assert fire(net).outcome.landed
    assert told(net) == [2]
    assert held(net) == {"H2": 96, "O2": 1, "Water": 10}
    assert calls == [(4, 2)], "one call, handed what its two times took"


def test_where_no_time_fits_it_is_not_enabled_and_the_refusal_names_the_place_and_its_limit():
    net = chemistry(water=9)
    assert enabling(net) == Enabling()
    held_back = TransitionStatuses.of(net, "React").held_back
    assert held_back is not None and (held_back.limit, held_back.place) == ("room", "Water")
    with pytest.raises(NotEnabledError) as refused:
        fire(net)
    assert refused.value.why == "no room in place 'Water': it has room for 1 and the firing needs 2"


def test_a_place_s_minimum_stops_the_count():
    net = chemistry(minimum=98)
    fire(net)
    assert told(net) == [1]
    assert held(net) == {"H2": 98, "O2": 2, "Water": 8}


def test_a_most_of_1_does_it_once_and_leaves_the_transition_enabled_to_fire_again():
    net = chemistry(water=0, batch_at_most=1)
    fire(net)
    assert enabling(net).enabled
    fire(net)
    assert told(net) == [1, 1]
    assert held(net) == {"H2": 96, "O2": 1, "Water": 4}


def test_below_its_least_it_is_not_enabled_and_where_the_least_fits_it_does_its_least():
    net = chemistry(batch_at_least=3)
    assert enabling(net) == Enabling()
    held_back = TransitionStatuses.of(net, "React").held_back
    assert held_back is not None and (held_back.limit, held_back.arc, held_back.place) == ("room", "w", "Water")
    with pytest.raises(NotEnabledError) as refused:
        fire(net)
    assert refused.value.why == "no room in place 'Water': it has room for 4 and the firing needs 6"
    at_five = chemistry(o2=5, batch_at_least=5)
    with pytest.raises(NotEnabledError) as refused:
        fire(at_five)
    assert refused.value.why == "no room in place 'Water': it has room for 4 and the firing needs 10", "at its least"
    kept = chemistry(water=0, minimum=95, batch_at_least=3)
    with pytest.raises(NotEnabledError) as refused:
        fire(kept)
    assert refused.value.why == "place 'H2' keeps 95: 100 are present and the firing would take 6"
    assert held(net) == {"H2": 100, "O2": 3, "Water": 6}, "nothing taken"
    emptied = chemistry(water=0, batch_at_least=3)
    fire(emptied)
    assert told(emptied) == [3]


def test_below_its_least_for_want_of_tokens_it_is_refused_as_with_no_binding():
    net = chemistry(o2=2, water=0, batch_at_least=3)
    assert enabling(net) == Enabling() and TransitionStatuses.of(net, "React").held_back is None
    with pytest.raises(NotEnabledError) as refused:
        fire(net)
    assert refused.value.why == "no binding"


def pour_away(w: list[str]) -> None:
    """Takes every water and gives nothing."""


def test_its_delay_starts_when_its_least_first_fits():
    drain = Transition("Drain", pour_away, inputs=[Arcs.take("w", "Water", list_of="all")], inline=True)
    net = chemistry(batch_at_least=3, timing=Timings.after(5 * SECOND), extra=(drain,))
    NetOperations.advance(net, by=10 * SECOND)
    status = TransitionStatuses.of_net(net)["React"]
    assert not status.enabling.enabled and status.enabled_since is None
    fire(net, "Drain")
    status = TransitionStatuses.of_net(net)["React"]
    assert status.enabling.enabled and status.enabled_since == NINE + 10 * SECOND
    assert status.due == NINE + 15 * SECOND and not status.firable


# --- examples 7 to 11: guards, filters, read arcs and inhibitor arcs ------------------------------


class Parcel(BaseModel):
    zone: str
    number: int


def shipping(function: Callable[..., Any], parcels: list[str], others: list[str], *, read: bool) -> Net:
    """``Parcels`` and ``Labels`` (or ``Vans``, read), each token keyed by its zone;
    ``Ship`` pairs a parcel with a label taken, or a van read, of its zone."""
    other = "van" if read else "label"
    arc = Arcs.read("van", "Vans") if read else Arcs.take("label", "Labels", list_of=1)
    return NetOperations.build([
        Place("Parcels", Parcel, [Parcel(zone=zone, number=n) for n, zone in enumerate(parcels, 1)], keys=("zone",)),
        Place("Vans" if read else "Labels", Parcel, [Parcel(zone=zone, number=n) for n, zone in enumerate(others, 1)],
              keys=("zone",)),
        Place("Shipped", Parcel),
        Transition(
            "Ship", function, inputs=[Arcs.take("parcel", "Parcels", list_of=1), arc],
            outputs=[Arcs.output("shipped", "Shipped", passes_on="parcel")],
            guard=Guards.same_key(("parcel", "zone"), (other, "zone")), batch=True,
        ),
    ], record_events=True)


def test_the_lists_come_in_the_order_of_the_times():
    handed: list[tuple[list, list]] = []

    def ship(parcel: list[Parcel], label: list[Parcel]) -> list[PassOn]:
        handed.append(([(p.zone, p.number) for p in parcel], [(each.zone, each.number) for each in label]))
        return [PassOn(each) for each in parcel]

    net = shipping(ship, ["north", "north", "south"], ["south", "north"], read=False)
    fire(net, "Ship")
    assert told(net) == [2]
    assert handed == [([("north", 1), ("south", 3)], [("north", 2), ("south", 1)])]


def test_a_guard_that_refuses_a_pairing_lowers_times():
    def no_bad(o: list[str]) -> bool:
        return o != ["bad"]

    net = chemistry(o2=["o", "bad", "o"], water=0, guard=Guards.function(no_bad))
    fire(net)
    assert told(net) == [2] and net.place("O2").tokens == ["bad"]
    unguarded = chemistry(o2=["o", "bad", "o"], water=0)
    fire(unguarded)
    assert told(unguarded) == [3]


def test_a_filter_that_refuses_a_token_lowers_times():
    def good(o: str) -> bool:
        return o != "bad"

    filtered = chemistry(o2=["o", "bad", "o"], water=0, oxygen_filter=Filters.function(good))
    fire(filtered)
    assert told(filtered) == [2] and filtered.place("O2").tokens == ["bad"]


def test_a_read_arc_hands_one_token_whatever_times_and_holds_it_shared_until_the_firing_ends():
    gate, handed = threading.Event(), []

    def slow(h: list[str], o: list[str], enzyme: str) -> list[str]:
        handed.append(enzyme)
        gate.wait(5)
        return react(h, o)

    spoil = Transition("Spoil", lambda enzyme: None, inputs=[Arcs.take("enzyme", "Enzyme")], inline=True)
    peek = Transition("Peek", lambda enzyme: None, inputs=[Arcs.read("enzyme", "Enzyme")], inline=True)
    net = chemistry(slow, water=0, enzyme=1, inputs=(Arcs.read("enzyme", "Enzyme"),), extra=(spoil, peek))

    async def go() -> None:
        firing = await NetOperations.fire(net, "React")
        assert firing is not None
        [flying] = NetOperations.firings_in_flight(net)
        assert flying.times == 3 and [token.arc for token in flying.tokens].count("enzyme") == 1
        assert flying.room_reserved == (("Water", 6),) and PlaceLimits.holding(net, "Water").coming == 6
        assert enabling(net, "Spoil") == Enabling(enabled=True, waiting_for_free_token=True), "held"
        assert enabling(net, "Peek").enabling_degree == 1, "shared"
        gate.set()
        await NetOperations.wait(net, [firing])
        assert enabling(net, "Spoil").enabling_degree == 1, "free once the firing ended"

    asyncio.run(go())
    assert handed == ["e1"]


def test_a_read_arc_that_a_guard_pairs_reads_the_first_time_s_token_every_time():
    handed: list[tuple[list, str]] = []

    def ship(parcel: list[Parcel], van: Parcel) -> list[PassOn]:
        handed.append(([each.number for each in parcel], van.zone))
        return [PassOn(each) for each in parcel]

    net = shipping(ship, ["north", "north", "south"], ["north", "south"], read=True)
    fire(net, "Ship")
    fire(net, "Ship")
    assert told(net) == [2, 1]
    assert handed == [([1, 2], "north"), ([3], "south")]


def test_an_inhibitor_arc_is_judged_once_before_any_time_takes():
    watched = (Arcs.inhibit("full", "O2", count=3),)
    blocked = chemistry(o2=3, water=0, inputs=watched)
    assert enabling(blocked) == Enabling(), "3 in O2, though the firing would leave none"
    asked: list[str] = []

    def counted(o: str) -> bool:
        asked.append(o)
        return True

    once = (Arcs.inhibit("full", "O2", count=9, filter=Filters.function(counted)),)
    net = chemistry(o2=5, water=0, capacity=None, inputs=once)
    asked.clear()
    assert enabling(net).enabled
    assert asked == ["o"] * 5, "each oxygen asked once, at the first time, not again for each of the 5"
    fire(net)
    assert told(net) == [5], "as without the inhibitor arc, which the times emptying O2 do not judge again"


# --- examples 12 and 13: output arcs ---------------------------------------------------------------


def test_each_output_arc_carries_its_number_for_each_time():
    def burn(h: list[str], o: list[str], spark: int = 2) -> Results:
        return Results(w=["w"] * 4, spark=["s"] * spark, ash=["a"] * len(h), kept=[PassOn(each) for each in h])

    outputs = (
        Arcs.output("spark", "Sparks", at_least=0, at_most=1),
        Arcs.output("ash", "Ash", count=Arcs.as_many_as("h")),
        Arcs.output("kept", "Kept", passes_on="h"),
    )
    def extra() -> tuple:
        return Place("Sparks", str), Place("Ash", str), Place("Kept", str)

    net = chemistry(burn, o2=2, water=0, outputs=outputs, extra=extra(), kwargs={"spark": 2})
    taken = list(net.place("H2").token_ids[:4])
    assert fire(net).outcome.landed
    assert told(net) == [2]
    assert {place: len(net.place(place).tokens) for place in ("Water", "Sparks", "Ash", "Kept")} == {
        "Water": 4, "Sparks": 2, "Ash": 4, "Kept": 4,
    }
    assert list(net.place("Kept").token_ids) == taken, "passed on with their ids"
    none = chemistry(burn, o2=2, water=0, outputs=outputs, extra=extra(), kwargs={"spark": 0})
    assert fire(none).outcome.landed, "a range of 0..1 carries 0 to times"
    over = chemistry(burn, o2=2, water=0, outputs=outputs, extra=extra(), kwargs={"spark": 3})
    assert not fire(over).outcome.landed, "but no more than times"


def test_a_number_the_arc_does_not_allow_fails_as_it_lands_and_every_token_goes_back():
    def three(h: list[str], o: list[str]) -> list[str]:
        return ["w"] * 3

    net = chemistry(three, o2=["o1", "o2", "o3"], h2=4, water=6)
    before = {place: (list(net.place(place).tokens), list(net.place(place).token_ids)) for place in ("H2", "O2", "Water")}
    outcome = fire(net).outcome
    assert not outcome.landed and outcome.kind == "result"
    assert "for each of the 2 times this batch firing does its transition" in str(outcome.error)
    assert {place: (list(net.place(place).tokens), list(net.place(place).token_ids)) for place in before} == before


def one_water(h: list[str], o: list[str]) -> Any:
    return "w"


def test_a_value_that_is_no_list_fails_as_it_lands():
    net = chemistry(one_water, o2=1, water=0)
    outcome = fire(net).outcome
    assert not outcome.landed and outcome.kind == "result"
    assert "a batch firing gives a list along every output arc" in str(outcome.error)


# --- examples 14 to 17: tokens in use, the first moment, tries, auto-concurrency -----------------------


def test_a_token_in_use_is_passed_over_and_lowers_times():
    gate, started = threading.Event(), threading.Event()

    def look(o: str) -> None:
        started.set()
        gate.wait(5)

    inspect_ = Transition("Inspect", look, inputs=[Arcs.read("o", "O2")])
    net = chemistry(o2=3, water=0, extra=(inspect_,))

    async def go() -> None:
        reading = await NetOperations.fire(net, "Inspect")
        assert reading is not None
        await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
        await NetOperations.fire(net, "React", wait=True)
        gate.set()
        await NetOperations.wait(net, [reading])

    asyncio.run(go())
    assert told(net) == [None, 2], "the oxygen being read is passed over"
    assert net.place("O2").tokens == ["o"]


def test_times_is_fixed_at_the_reservation_and_tokens_that_arrive_before_the_launch_are_not_added():
    seen: list[tuple[int, Optional[int]]] = []

    def counted(h: list[str], o: list[str], firing: FiringInfo) -> list[str]:
        seen.append((len(o), firing.times))
        return react(h, o)

    net = chemistry(counted, o2=2, water=0, waits_for_launch=True)

    async def go() -> None:
        await NetOperations.fire(net, "React")
        [reserved] = NetOperations.firings_reserved(net)
        assert reserved.times == 2
        NestedNets.put(net, "O2", ["o", "o"])
        await NetOperations.launch(net, "React", wait=True)

    asyncio.run(go())
    assert seen == [(2, 2)]
    assert held(net)["O2"] == 2


def test_a_second_try_is_handed_the_same_tokens_and_times():
    tries: list[tuple[list[str], Optional[int]]] = []

    def flaky(h: list[str], o: list[str], firing: FiringInfo) -> list[str]:
        tries.append((list(o), firing.times))
        if len(tries) == 1:
            raise RuntimeError("the first try fails")
        return react(h, o)

    net = chemistry(flaky, o2=["a", "b"], water=0, tries=2, wait_between_tries=Timings.after(datetime.timedelta(0)))
    assert fire(net).outcome.landed
    assert tries == [(["a", "b"], 2), (["a", "b"], 2)]


def test_with_auto_concurrency_its_enabling_degree_counts_batch_firings_each_of_its_times():
    gate = asyncio.Event()

    async def slow(h: list[str], o: list[str]) -> list[str]:
        await gate.wait()
        return react(h, o)

    net = chemistry(slow, o2=6, water=0, batch_at_most=2, auto_concurrency=2)
    assert enabling(net) == Enabling(enabled=True, enabling_degree=2), "5 times fit, 2, 2 and 1; two may be in flight"

    async def go() -> None:
        first = await NetOperations.fire(net, "React")
        second = await NetOperations.fire(net, "React")
        assert [flying.times for flying in NetOperations.firings_in_flight(net)] == [2, 2]
        assert enabling(net) == Enabling()
        gate.set()
        await NetOperations.wait(net, [each for each in (first, second) if each is not None])

    asyncio.run(go())
    assert held(net)["O2"] == 2


# --- examples 18 and 20 ------------------------------------------------------------------------------


class Vehicle(BaseModel):
    name: str
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


def test_a_token_that_carries_a_net_is_taken_and_passed_on_and_lands():
    def cabin() -> Net:
        return NetOperations.build([Place("Seats", str, ["Ada"], port=True)])

    def park(vehicle: list[Vehicle]) -> list[PassOn]:
        return [PassOn(each) for each in vehicle]

    net = NetOperations.build([
        Place("Depot", Vehicle, [Vehicle(name="Bus", cabin=cabin()), Vehicle(name="Tram", cabin=cabin())],
              nested=True, stepping="passive"),
        Place("Away", Vehicle, nested=True, stepping="passive"),
        Transition(
            "Park", park, inputs=[Arcs.take("vehicle", "Depot", list_of=1)],
            outputs=[Arcs.output("away", "Away", passes_on="vehicle")], batch=True,
        ),
    ], record_events=True)
    ids = list(net.place("Depot").token_ids)
    assert fire(net, "Park").outcome.landed
    assert told(net) == [2]
    assert [each.name for each in net.place("Away").tokens] == ["Bus", "Tram"]
    assert list(net.place("Away").token_ids) == ids


def test_a_function_that_asks_for_its_firing_reads_times_and_none_where_it_does_not_fire_in_batches():
    seen: list[Optional[int]] = []

    def counted(h: list[str], o: list[str], firing: FiringInfo) -> list[str]:
        seen.append(firing.times)
        return react(h, o)

    def single(h: list[str], o: list[str], firing: FiringInfo) -> list[str]:
        seen.append(firing.times)
        return react(h, o)

    fire(chemistry(counted))
    fire(chemistry(single, batch=False))
    assert seen == [2, None]


# --- what else the build reckons -------------------------------------------------------------------


def test_a_priority_function_is_asked_of_the_first_time_s_binding():
    asked: list[tuple[list[str], list[str]]] = []

    def urgency(h: list[str], o: list[str]) -> float:
        asked.append((list(h), list(o)))
        return 1.0

    from petritype import Priorities

    net = chemistry(o2=["a", "b"], water=0, priority=Priorities.function(urgency))
    fire(net)
    assert told(net) == [2]
    assert asked and all(each == (["h", "h"], ["a"]) for each in asked)


def test_a_transition_that_does_not_fire_in_batches_tells_no_times():
    net = chemistry(batch=False)
    fire(net)
    assert told(net) == [None]
    assert held(net) == {"H2": 98, "O2": 2, "Water": 8}


def test_into_a_place_of_lists_an_arc_reads_a_list_as_a_list_of_tokens_each_a_list():
    def pack(item: list[int]) -> list[list[int]]:
        return [[each] for each in item]

    def packing(function: Callable[..., Any]) -> Net:
        return NetOperations.build([
            Place("Items", int, [1, 2, 3]), Place("Boxes", list[int]),
            Transition("Pack", function, inputs=[Arcs.take("item", "Items", list_of=1)],
                       outputs=[Arcs.output("box", "Boxes")], batch=True),
        ])

    net = packing(pack)
    assert fire(net, "Pack").outcome.landed
    assert net.place("Boxes").tokens == [[1], [2], [3]]

    def one_list(item: list[int]) -> list[int]:
        return item

    with pytest.raises(TypeError):
        packing(one_list)


def test_where_its_least_fits_only_counting_tokens_in_use_it_waits_for_a_free_token():
    gate, started = threading.Event(), threading.Event()

    def look(o: str) -> None:
        started.set()
        gate.wait(5)

    inspect_ = Transition("Inspect", look, inputs=[Arcs.read("o", "O2")])
    net = chemistry(o2=3, water=0, batch_at_least=3, extra=(inspect_,))

    async def go() -> None:
        reading = await NetOperations.fire(net, "Inspect")
        assert reading is not None
        await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
        assert enabling(net) == Enabling(enabled=True, waiting_for_free_token=True)
        with pytest.raises(TokensBeingReadError):
            await NetOperations.fire(net, "React")
        gate.set()
        await NetOperations.wait(net, [reading])
        assert enabling(net) == Enabling(enabled=True, enabling_degree=1)

    asyncio.run(go())


def test_where_its_tokens_alone_give_fewer_times_than_its_least_no_limit_is_told_as_holding_it_back():
    net = chemistry(o2=1, water=9, batch_at_least=2)
    assert enabling(net) == Enabling()
    assert TransitionStatuses.of(net, "React").held_back is None, (
        "one time's tokens, below the least, whatever the room"
    )
    with pytest.raises(NotEnabledError) as refused:
        fire(net)
    assert refused.value.why == "no binding"
