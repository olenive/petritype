"""The engine's room in the nets that tokens carry held to a plain reckoning, on random
small nets (``Arcs.reach``, ``PlaceLimits``).

Each net has garages, each a carried net whose place ``Bays`` has a capacity or none,
buses, and one or two transitions that take a garage, name ``Bays`` in their reach with
a number and hand the garage back; a reach that removes and states no put has its transition
function take a token from the bays instead, putting none, and a swap has it take one and put
its count. The reckoning, kept here, works out the room each firing holds in the bays
from the firings reserved or in flight themselves, never from what the engine keeps;
and which garage and how many buses the next firing takes, trying the garages its
filter accepts oldest first: one is taken only where its bays have room for the
entry's most less the one a swap removes, none where it puts none, or, where the
number follows an arc that takes all, for the entry's least, that arc then taking no
more than the room; and, for a swap, only where its bays hold a token to remove. After each of a run
of random acts the two must agree on what each ``Bays`` holds, the room each firing
reserved, which transitions are enabled, the garage and buses a firing takes and what
an arc that takes all leaves behind, why a transition is refused, and the bays after a
landing; a write from outside is refused exactly where the reckoning says; and no
``Bays`` ever holds more than its capacity."""

import asyncio
import inspect
import random
from collections import Counter
from dataclasses import dataclass
from functools import partial
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, CarriedPlace, EnablingDegrees, Filters, HeldByFiringError, Launched, LeftBehind, Net, NetOperations,
    NestedNets, NotEnabledError, PassOn, PathStep, Place, PlaceFullError, PlaceLimits, Reserved, Results,
    Transition, TransitionStatuses,
)
from petritype.core.events import LaunchedToken

from firing_helpers import landed

FOLLOWS_ALL = ("as_many", "passes_on", "most_as_many")  # the number follows ``buses``, which takes all
FOLLOWS_BUS = ("most_as_bus", "passes_on_bus")  # the number follows ``bus``, which takes one or two
# "none": the entry removes and puts none, the transition function only takes; "swap": it removes 1 and
# puts its count.
ENTRIES = ("count", "range", "none", "swap", *FOLLOWS_ALL, *FOLLOWS_BUS)


def bays(garage: Net) -> list[int]:
    return list(garage.place("Bays").tokens)


def roomy(garage: Net) -> bool:
    return len(bays(garage)) <= 1


def busy(garage: Net) -> bool:
    return len(bays(garage)) >= 1


FILTERS = {"roomy": roomy, "busy": busy}


@dataclass
class Spec:
    """One transition: its reach entry on ``Bays`` (``ENTRIES``), ``k`` the count or
    most of ``count`` and ``range`` or how many ``bus`` takes, the least of ``buses``,
    the filter on the garage, its auto-concurrency and whether it waits for its launch."""

    name: str
    entry: str
    k: int
    least: int
    filter: Optional[str]
    auto: int
    waits: bool

    @property
    def bus_arc(self) -> Optional[str]:
        return "buses" if self.entry in FOLLOWS_ALL else "bus" if self.entry in FOLLOWS_BUS else None


def allows(spec: Spec, took: int) -> tuple[int, int]:
    """The least and the most the transition function may put into ``Bays``, read as
    an output arc's number is, ``took`` the buses its bus arc took."""
    if spec.entry in ("count", "swap"):
        return spec.k, spec.k
    if spec.entry == "none":
        return 0, 0
    if spec.entry == "range":
        return 0, spec.k
    if spec.entry in ("as_many", "passes_on", "passes_on_bus"):
        return took, took
    return 0, took


def puts(spec: Spec, present: list[int], taken: list[int]) -> list[int]:
    """What the transition function puts into ``Bays``: the buses for an entry that
    passes them on, else new tokens, as many as the entry allows chosen by the
    firing's values."""
    if spec.entry in ("passes_on", "passes_on_bus"):
        return list(taken)
    least, most = allows(spec, len(taken))
    return [20 + i for i in range(least + (len(present) + sum(taken)) % (most - least + 1))]


def removes(spec: Spec, present: list[int]) -> int:
    """How many of the bays' oldest tokens the transition function takes: one,
    where there is one, for an entry that puts none, one for a swap, and none
    otherwise."""
    return 1 if (spec.entry == "none" and present) or spec.entry == "swap" else 0


def reserves(spec: Spec, took: int) -> int:
    """The room a firing reserves in bays with a capacity: the entry's most less the
    least it removes, one for a swap."""
    return max(allows(spec, took)[1] - (1 if spec.entry == "swap" else 0), 0)


def _transition(spec: Spec) -> Transition:
    """The transition ``spec`` tells, its transition function putting what ``puts`` says."""
    reach = {
        "count": Arcs.reach("Bays", count=spec.k),
        "range": Arcs.reach("Bays", at_least=0, at_most=spec.k),
        "none": Arcs.reach("Bays", removes_at_most="any"),
        "swap": Arcs.reach("Bays", count=spec.k, removes=1),
        "as_many": Arcs.reach("Bays", count=Arcs.as_many_as("buses")),
        "passes_on": Arcs.reach("Bays", passes_on="buses"),
        "most_as_many": Arcs.reach("Bays", at_most=Arcs.as_many_as("buses")),
        "most_as_bus": Arcs.reach("Bays", at_least=0, at_most=Arcs.as_many_as("bus")),
        "passes_on_bus": Arcs.reach("Bays", passes_on="bus"),
    }[spec.entry]
    chosen: dict[str, Any] = {} if spec.filter is None else {"filter": Filters.function(FILTERS[spec.filter])}
    inputs = [Arcs.take("garage_net", "Garages", reaches=[reach], **chosen)]
    if spec.bus_arc == "buses":
        inputs.append(Arcs.take("buses", "Buses", list_of="all", **({"at_least": spec.least} if spec.least else {})))
    elif spec.bus_arc == "bus":
        inputs.append(Arcs.take("bus", "Buses", list_of=None if spec.k == 1 else spec.k))
    listed = spec.bus_arc == "buses" or spec.k == 2

    def run(**given: Any) -> Results:
        garage = given["garage_net"]
        taken = given[spec.bus_arc] if spec.bus_arc else []
        taken = taken if isinstance(taken, list) else [taken]
        if removes(spec, bays(garage)):
            NestedNets.take(garage, "Bays")
        made = puts(spec, bays(garage), taken)
        if made:
            passes = spec.entry in ("passes_on", "passes_on_bus")
            NestedNets.put(garage, "Bays", [PassOn(token) for token in taken] if passes else made)
        return Results(garage_net=PassOn(garage))

    names = ["garage_net", *([spec.bus_arc] if spec.bus_arc else [])]
    run.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY) for name in names], return_annotation=Results,
    )
    run.__annotations__ = {"garage_net": Net, "return": Results} | (
        {spec.bus_arc: list[int] if listed else int} if spec.bus_arc else {}
    )
    return Transition(
        spec.name, run, inline=True, inputs=inputs,
        outputs=[Arcs.output("garage_net", "Garages", passes_on="garage_net")],
        auto_concurrency=spec.auto, waits_for_launch=spec.waits,
    )


def _net(seed: int) -> tuple[Net, dict[str, Spec]]:
    """Two to four garages, each its own template so that a refusal names which, and
    one or two transitions."""
    rng = random.Random(seed)
    garages = []
    for i in range(rng.randint(2, 4)):
        capacity = None if rng.random() < 0.25 else rng.randint(1, 3)
        present = [rng.randint(0, 9) for _ in range(rng.randint(0, capacity if capacity is not None else 3))]
        port = rng.random() < 0.5
        garages.append(NetOperations.build(
            [Place("Bays", int, present, port=port, capacity=capacity)], template=f"Garage{i}", exposed=not port,
        ))
    buses = [rng.randint(0, 9) for _ in range(rng.randint(0, 4))]
    specs = {}
    for t in range(rng.randint(1, 2)):
        entry = rng.choice(ENTRIES)
        k = rng.randint(1, 3) if entry in ("count", "range") else rng.randint(1, 2)
        specs[f"T{t}"] = Spec(
            f"T{t}", entry, k, rng.choice((0, 1)), rng.choice((None, None, "roomy", "busy")), rng.choice((1, 1, 2)),
            rng.random() < 0.4,
        )
    net = NetOperations.build([
        Place("Garages", Net, garages, nested=True, stepping="passive"), Place("Buses", int, buses),
        *[_transition(spec) for spec in specs.values()],
    ], exposed=True)
    return net, specs


# --- the reckoning -----------------------------------------------------------------------


@dataclass
class State:
    """The garages by id, those held by a firing included; each firing reserved or in
    flight by id, as its transition's spec, the garage it took and how many buses; and
    the room reserved in each garage's bays: the entry's most less what it removes at
    the least for each firing that took it, where the bays have a capacity."""

    garages: dict[int, Net]
    flights: dict[int, tuple[Spec, int, int]]
    coming: dict[int, int]


def state(net: Net, specs: dict[str, Spec]) -> State:
    place = net.place("Garages")
    garages = dict(zip(place.token_ids, place.tokens))
    flights = {}
    for firing in (*NetOperations.firings_reserved(net), *NetOperations.firings_in_flight(net)):
        at = next(index for index, token in enumerate(firing.tokens) if token.arc == "garage_net")
        garages[firing.tokens[at].id] = firing.values[at]
        took = sum(1 for token in firing.tokens if token.arc in ("bus", "buses"))
        flights[firing.firing] = (specs[firing.transition], firing.tokens[at].id, took)
    coming = dict.fromkeys(garages, 0)
    for spec, garage, took in flights.values():
        if garages[garage].place("Bays").capacity is not None:
            coming[garage] += reserves(spec, took)
    return State(garages, flights, coming)


def room(garage: Net, coming: int) -> Optional[int]:
    capacity = garage.place("Bays").capacity
    return None if capacity is None else capacity - len(bays(garage)) - coming


def reckon(net: Net, spec: Spec, now: State) -> tuple[Optional[tuple[int, int]], str]:
    """The garage, by id, and how many buses the next firing of ``spec`` takes; or
    ``None`` and why not, in the refusal's words."""
    if sum(1 for each, _g, _t in now.flights.values() if each.name == spec.name) >= spec.auto:
        return None, f"its auto-concurrency, {spec.auto}, is reached"
    place = net.place("Garages")
    accepted = [
        (garage, token) for garage, token in zip(place.token_ids, place.tokens)
        if spec.filter is None or FILTERS[spec.filter](token)
    ]
    if spec.entry == "swap":
        accepted = [(garage, token) for garage, token in accepted if bays(token)]  # a bay to remove
    buses = len(net.place("Buses").tokens)
    fixed = spec.k if spec.bus_arc == "bus" else 0
    if not accepted or buses < (spec.least if spec.bus_arc == "buses" else fixed):
        return None, "no binding"
    for garage, token in accepted:
        left = room(token, now.coming[garage])
        if spec.bus_arc == "buses":
            least = 0 if spec.entry == "most_as_many" else spec.least  # the entry's least
            takes = buses if left is None else min(buses, left)
            # A garage with which the arc that takes all falls short of its own least
            # is passed over too, as any token is that leaves the firing no binding.
            if (left is None or left >= least) and takes >= spec.least:
                return (garage, takes), ""
        elif left is None or left >= reserves(spec, fixed):  # room for the entry's most, less the swap's removal
            return (garage, fixed), ""
    garage, token = accepted[0]
    needs = spec.least if spec.bus_arc == "buses" else reserves(spec, fixed)
    left = room(token, now.coming[garage])
    return None, (
        f"no room in place 'Bays' of net {token.template!r}, which token {garage} of place 'Garages' carries: it has "
        f"room for {left} and the firing needs {needs}"
    )


def bay_key(garage: int) -> CarriedPlace:
    return CarriedPlace((PathStep("Garages", garage, ""),), "Bays")


# --- the comparison ----------------------------------------------------------------------


def _holds(net: Net, specs: dict[str, Spec], where: str) -> State:
    """What each garage's bays hold and the room each firing reserved, compared."""
    now = state(net, specs)
    for garage, token in now.garages.items():
        holding, present = PlaceLimits.holding(token, "Bays"), len(bays(token))
        capacity = token.place("Bays").capacity
        if capacity is None:
            assert (holding.present, holding.out, holding.coming, holding.room) == (present, 0, 0, None), where
            continue
        held = present + now.coming[garage]
        assert (holding.present, holding.out, holding.coming, holding.held, holding.room) == (
            present, 0, now.coming[garage], held, capacity - held,
        ), f"{where}: what the bays of garage {garage} hold"
        assert held <= capacity, f"{where}: the bays of garage {garage} over their capacity"
    told = {
        firing.firing: firing.room_reserved
        for firing in (*NetOperations.firings_in_flight(net), *NetOperations.firings_reserved(net))
    }
    reckoned_rooms = {
        firing: ((bay_key(garage), reserves(spec, took)),)
        if now.garages[garage].place("Bays").capacity is not None and reserves(spec, took) else ()
        for firing, (spec, garage, took) in now.flights.items()
    }
    assert told == reckoned_rooms, f"{where}: the room each firing reserved"
    return now


def _compare(net: Net, specs: dict[str, Spec], where: str) -> tuple[State, dict[str, tuple[Optional[tuple[int, int]], str]]]:
    """``_holds``, and which transitions are enabled, with which garage and how many buses."""
    now = _holds(net, specs, where)
    found = {name: reckon(net, spec, now) for name, spec in specs.items()}
    statuses = TransitionStatuses.of_net(net)
    for name, (choice, _why) in found.items():
        assert statuses[name].enabling.enabled == (choice is not None), f"{where}: {name} enabled"
        if choice is None:
            continue
        transition = net.transition_named(name)
        assert transition is not None
        binding, _launchable = EnablingDegrees.oldest(net, transition)
        assert binding is not None
        taken = {item.arc.name: item.indices for item in binding.incoming}
        assert net.place("Garages").token_ids[taken["garage_net"][0]] == choice[0], f"{where}: {name}'s garage"
        assert len(taken.get("buses", taken.get("bus", ()))) == choice[1], f"{where}: {name}'s buses"
    return now, found


async def _acts(net: Net, specs: dict[str, Spec], seed: int) -> Counter:
    """Twenty random acts on ``net``, the engine and the reckoning compared before each
    and after the last, and what the bays hold compared too as each firing launches,
    in flight before its inline transition function runs; what was done, counted."""
    rng = random.Random(10_000 + seed)
    events: list[Any] = []
    done: Counter = Counter()

    def watch(event: Any, _path: Any, _net: Net) -> None:
        events.append(event)
        if isinstance(event, Launched):
            _holds(net, specs, f"net {seed}, as firing {event.firing} launched")
            done["seen in flight"] += 1

    NetOperations.observe(net, watch, inside=False, stop_on_failure=True)
    pending: dict[int, tuple[int, list[int], list[int]]] = {}  # garage, bays before and once landed
    for step in range(20):
        where = f"net {seed}, act {step}"
        now, found = _compare(net, specs, where)
        roll = rng.random()
        if roll < 0.55:
            name = rng.choice(list(specs)) if roll < 0.45 else None
            if name is not None and found[name][0] is None:
                with pytest.raises(NotEnabledError) as refused:
                    await NetOperations.fire(net, name)
                assert refused.value.why == found[name][1], f"{where}: why {name} is refused"
                done["refused for room" if found[name][1].startswith("no room") else "refused otherwise"] += 1
                continue
            garage_ids, bus_ids = net.place("Garages").token_ids, net.place("Buses").token_ids
            buses = list(net.place("Buses").tokens)
            present = {garage: bays(token) for garage, token in now.garages.items()}
            events.clear()
            firing = await NetOperations.fire(net, name)
            ready = [each for each, (choice, _why) in found.items() if choice is not None]
            if not ready:
                assert firing is None, f"{where}: the net's choice fired with nothing enabled"
                continue
            assert firing is not None and firing.transition in ready, f"{where}: what fired"
            spec, choice = specs[firing.transition], found[firing.transition][0]
            assert choice is not None and choice[0] in garage_ids
            garage, takes = choice
            told = next(
                event for event in events
                if isinstance(event, (Reserved, Launched)) and event.firing == firing.id and event.tokens is not None
            )
            arc = spec.bus_arc
            assert told.tokens == (
                LaunchedToken("garage_net", "Garages", garage, "take"),
                *[LaunchedToken(arc, "Buses", each, "take") for each in bus_ids[:takes] if arc],
            ), f"{where}: the tokens {firing.transition} took"
            left = len(buses) - takes if arc == "buses" else 0
            assert told.left_behind == ((LeftBehind("buses", left, bay_key(garage), "room"),) if left else ()), where
            done["left behind"] += bool(left)
            before = present[garage]
            after = before[removes(spec, before):] + puts(spec, before, buses[:takes])
            done["fired"] += 1
            if spec.entry == "none":
                done["put none"] += 1
                full = room(now.garages[garage], now.coming[garage]) == 0
                done["put none, its bays full"] += full
            done["swapped"] += spec.entry == "swap"
            if firing.reserved:
                pending[firing.id] = (garage, before, after)
            else:
                landed(firing)
                assert bays(now.garages[garage]) == after, f"{where}: the bays once {firing.transition} landed"
        elif roll < 0.7:
            reserved = NetOperations.firings_reserved(net)
            if reserved:
                firing_id = rng.choice(reserved).firing
                garage, _before, after = pending.pop(firing_id)
                landed(await NetOperations.launch(net, firing=firing_id, wait=True))
                assert bays(now.garages[garage]) == after, f"{where}: the bays once firing {firing_id} landed"
                done["launched"] += 1
        elif roll < 0.75:
            cancelled = await NetOperations.cancel_in_flight(net)
            assert sorted(firing.id for firing in cancelled) == sorted(pending), where
            for garage, before, _after in pending.values():
                assert bays(now.garages[garage]) == before, f"{where}: the bays once cancelled"
            done["cancelled"] += len(pending)
            pending.clear()
        elif roll < 0.8:
            NestedNets.put(net, "Buses", [rng.randint(0, 9) for _ in range(rng.randint(1, 2))])
        else:
            garage = rng.choice(list(now.garages))
            token, number = now.garages[garage], rng.randint(1, 2)
            held = any(each == garage for _s, each, _t in now.flights.values())
            left, put = room(token, now.coming[garage]), rng.random() < 0.5
            if not put and number > len(bays(token)):
                continue
            write = partial(NestedNets.put, token, "Bays", [5] * number) if put else partial(
                NestedNets.take, token, "Bays", number,
            )
            full = put and left is not None and number > left
            reasons = [PlaceFullError] * full + [HeldByFiringError] * held
            if not reasons:
                write()
            else:
                with pytest.raises(reasons[0]) as refused:
                    write()
                assert [type(each) for each in (refused.value, *refused.value.also)] == reasons, "every reason, in order"
                done["refused while held" if held else "refused for capacity"] += 1
    _compare(net, specs, f"net {seed}, after the last act")
    return done


def run_block(block: int) -> Counter:
    """Fifty nets, their acts counted, and how many nets."""
    done: Counter = Counter()
    for seed in range(block * 50, block * 50 + 50):
        made = _net(seed)
        done["nets"] += 1
        done += asyncio.run(_acts(*made, seed))
    return done


@pytest.mark.parametrize("block", range(4))
def test_the_engine_reads_the_room_in_carried_nets_as_the_plain_reckoning_does(block: int):
    """Two hundred random nets, fifty for each block, of two to four garages whose
    bays have a capacity of 1 to 3 or none, up to four buses, and one or two
    transitions that take a garage, with a filter on it now and then: their reach on
    ``Bays`` a count of 1 to 3, a range from none to 1 to 3, as many as an arc that
    takes all the buses took, with a least of 0 or 1, as a count, a most or passing
    the buses on, or as many as an arc that takes one or two buses took, as a most or
    passing them on, or a removal alone, whose transition function takes a bay and puts
    none, or a swap of a count of 1 to 3, whose transition function takes a bay and puts
    its count; auto-concurrency 1 or 2, waiting for their launch now and then. Twenty
    acts each."""
    done = run_block(block)
    assert done["nets"] == 50
    assert done["fired"] >= 150 and done["launched"] >= 15, f"the nets do something: {done}"
    assert done["seen in flight"] >= 100 and done["cancelled"] >= 5, f"the nets do something: {done}"
    assert done["refused for room"] >= 5 and done["refused for capacity"] >= 10, f"the limits bite: {done}"
    assert done["left behind"] >= 3 and done["refused while held"] >= 5, f"the limits bite: {done}"
    assert done["put none"] >= 20 and done["put none, its bays full"] >= 1, f"a removal alone is met, full bays too: {done}"
    assert done["swapped"] >= 5, f"a swap is met: {done}"
