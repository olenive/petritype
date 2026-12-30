"""Nets as tokens.

The transit example (``examples/tokens_as_nets/transit.py``) is the acceptance net. It runs
its journey on its own: each vehicle's state is where its door tokens are in its cabin,
``Doors Open`` or ``Doors Closed``, which the city's guards read in the vehicle they are
handed, so the engine's own choice, the city and its cabins in turn, carries every
passenger to ``Arrived`` with nothing held back. The story it
tells from its seed is pinned here as ``JOURNEY``. Paths are tuples of ``PathStep``
values, and a firing inside a cabin is told as an ``InnerFiring``.
"""

from unittest.mock import ANY
import asyncio
from copy import deepcopy
import random
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.tokens_as_nets import transit  # noqa: E402
from examples.tokens_as_nets.transit import (  # noqa: E402
    PASSENGERS, WAITING, Vehicle, build_cabin, build_city, everyone_arrived, journey, step,
)
from petritype import Counts, FiringCounts, PassOn, TransitionStatuses  # noqa: E402
from petritype.core.events import (  # noqa: E402
    Added, ArcToken, Failed, InnerFiring, Landed, Launched, LaunchedToken, Nested, ParamChanged, PathStep,
    Removed,
)
from petritype.core.net_components import (  # noqa: E402
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
    NetParams,
    TransitionFailedError,
)
from petritype.core.filters import Guards  # noqa: E402
from petritype.runtime import ExecutionMode, Extend, RunContext, Runner, SetParam  # noqa: E402
from firing_helpers import fire_and_land


def run(coroutine):
    return asyncio.run(coroutine)


async def steps(net: Net, count: int) -> list:
    """``count`` firings of the engine's own choosing; what each fired."""
    return [await step(net) for _ in range(count)]


async def until(net: Net, name, budget: int = 100) -> list:
    """Step until a firing that is ``name`` (a transition of the city's, or an
    ``InnerFiring``); what each fired, that one last."""
    fired = []
    while not fired or fired[-1] != name:
        assert len(fired) < budget, f"no {name} within {budget} firings: {fired}"
        fired.append(await step(net))
    return fired


def enabled(net: Net) -> list[str]:
    """The names of the transitions of ``net`` itself that can fire now."""
    return [name for name, status in TransitionStatuses.of_net(net).items() if status.enabling.enabled]


def tokens(net: Net, place: str) -> list:
    return list(net.place_named(place).tokens)


def firings(events) -> list[tuple[tuple[PathStep, ...], str]]:
    """``(path, transition)`` for every firing in the log that landed, outer ones
    with an empty path, in the order they landed. Each firing is told at both its
    moments, ``Launched`` then ``Landed`` (or ``Failed``, which is not counted), by
    the same net under the same id, path and transition, every one launched once
    and ended once: checked here."""
    in_flight: dict[tuple[int | None, int], tuple[tuple[PathStep, ...], str]] = {}
    out = []
    for event in events:
        path, net, told = (event.path, event.nested_id, event.event) if isinstance(event, Nested) else ((), None, event)
        if isinstance(told, Launched):
            assert (net, told.firing) not in in_flight, f"firing {told.firing} launched twice"
            in_flight[(net, told.firing)] = (path, told.transition)
        elif isinstance(told, (Landed, Failed)):
            assert in_flight.pop((net, told.firing), None) == (path, told.transition), f"{told} was never launched"
            if isinstance(told, Landed):
                out.append((path, told.transition))
    assert not in_flight, f"launched and never ended: {in_flight}"
    return out


def at(place: str, token: int, net: str = "cabin") -> tuple[PathStep, ...]:
    """The path to the net named ``net`` in the token ``token`` of ``place``."""
    return (PathStep(place, token, net),)


BUS_AT_DEPOT, BUS_AT_CENTRAL, BUS_AT_HARBOUR = at("Depot", 1), at("Central", 11), at("Harbour", 16)
FERRY_AT_HARBOUR, FERRY_AT_AIRPORT = at("Harbour", 2), at("Airport", 21)

# The story the transit city tells from its seed, every firing with the path of the cabin
# it happened in (outer ones with an empty path). The city and its two cabins launch in turn,
# and one with nothing to fire is passed over. The bus boards three at the depot and then the
# ferry two at the harbour, each passenger settling as the next one boards. The city, with
# nothing else to fire, signals the bus, which closes its doors, departs and arrives at
# Central, where they come to the door and alight one by one; it opens for boarding, takes two
# more on to the harbour and sets them down there. Then the ferry and the bus are signalled,
# close their doors and go, and the ferry's passengers alight at the airport.
OUTER = ()
JOURNEY = [
    (OUTER, "Board Depot"), (BUS_AT_DEPOT, "Sit"), (OUTER, "Board Depot"), (BUS_AT_DEPOT, "Sit"),
    (OUTER, "Board Depot"), (BUS_AT_DEPOT, "Stand"),
    (OUTER, "Board Harbour"), (FERRY_AT_HARBOUR, "Go Below"), (OUTER, "Board Harbour"), (FERRY_AT_HARBOUR, "Go Below"),
    (OUTER, "Signal Depot"), (BUS_AT_DEPOT, "Close Doors"), (FERRY_AT_HARBOUR, "Go Up"),
    (OUTER, "Depart Depot"), (FERRY_AT_HARBOUR, "Go Up"), (OUTER, "Arrive"),
    (BUS_AT_CENTRAL, "Go To Door"), (OUTER, "Alight Central"),
    (BUS_AT_CENTRAL, "Go To Door"), (OUTER, "Alight Central"),
    (BUS_AT_CENTRAL, "Go To Door From Standing"), (OUTER, "Alight Central"),
    (BUS_AT_CENTRAL, "Clear Announcement"),
    (OUTER, "Board Central"), (BUS_AT_CENTRAL, "Sit"), (OUTER, "Board Central"), (BUS_AT_CENTRAL, "Sit"),
    (OUTER, "Signal Central"), (BUS_AT_CENTRAL, "Close Doors"),
    (OUTER, "Depart Central"), (OUTER, "Arrive"),
    (BUS_AT_HARBOUR, "Go To Door"), (OUTER, "Alight Harbour"),
    (BUS_AT_HARBOUR, "Go To Door"), (OUTER, "Alight Harbour"),
    (BUS_AT_HARBOUR, "Clear Announcement"),
    (OUTER, "Signal Harbour"), (FERRY_AT_HARBOUR, "Close Doors"),
    (OUTER, "Signal Harbour"), (FERRY_AT_HARBOUR, "Close Doors"), (BUS_AT_HARBOUR, "Close Doors"),
    (OUTER, "Depart Harbour"), (OUTER, "Depart Harbour"), (OUTER, "Arrive"),
    (FERRY_AT_AIRPORT, "Go To Door From Upper Deck"), (OUTER, "Alight Airport"),
    (FERRY_AT_AIRPORT, "Go To Door From Upper Deck"), (OUTER, "Alight Airport"),
]


# --- small nets --------------------------------------------------------------------------


def tick(x: int) -> int:
    return x + 1


def build_counter(start: list[int], template: str = "Counter") -> Net:
    """``Low -Up-> High``: one firing per seed token. ``Low`` is a port, where the
    program puts more when every net around the counter is declared exposed."""
    return NetOperations.build([
        Place("Low", int, start, port=True),
        Transition("Up", tick, inputs=[Arcs.take("x", "Low")], outputs=[Arcs.output("high", "High")]),
        Place("High", int),
    ], params={"limit": 10}, template=template)


class Box(BaseModel):
    """A token holding one named inner net."""

    label: str
    inner: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"counter": self.inner}


class Crate(BaseModel):
    """A token holding two named inner nets."""

    left: Net
    right: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"left": self.left, "right": self.right}


def build_shelf(boxes: list[Box], stepping=None, record_events: bool = True, **options) -> Net:
    """An outer net with nothing of its own to fire: ``Shelf`` holds boxes, under
    ``stepping`` (the default when ``None``)."""
    return NetOperations.build([
        Place("Shelf", Box, boxes, nested=True, stepping=stepping),
    ], record_events=record_events, **options)


# --- declaring nested tokens ----------------------------------------------------------------


class TestDeclaringNestedTokens:

    def test_a_vehicle_place_builds_and_its_inner_net_is_found(self):
        city = build_city()
        bus = tokens(city, "Depot")[0]
        assert NestedNets.of(bus) == {"cabin": bus.cabin}
        assert bus.cabin.template == "Cabin"

    def test_a_net_is_its_own_unnamed_inner_net(self):
        inner = build_counter([1])
        assert NestedNets.of(inner) == {"": inner}
        outer = NetOperations.build([
            Place("Nets", Net, [inner], nested=True),
        ])
        assert [step for step, _inner in NestedNets.walk(outer)] == [PathStep("Nets", 1, "")]

    def test_a_token_without_the_protocol_is_refused_at_seed_time(self):
        with pytest.raises(TypeError, match="nested but its token cannot hold nets"):
            Place("Shelf", int, [1], nested=True)

    def test_a_token_without_the_protocol_is_refused_at_deposit_time(self):
        def make(x: int) -> object:
            return object()

        net = NetOperations.build([
            Place("Seed", int, [1]),
            Transition(
                "Make", make,
                inputs=[Arcs.take("x", "Seed")],
                outputs=[Arcs.output("shelf", "Shelf")],
            ),
            Place("Shelf", object, nested=True),
        ])
        # A deposit that does not fit its place fails the firing as it lands, the
        # error its cause, after recording the firing as Failed.
        with pytest.raises(TransitionFailedError, match="failed as it landed") as failed:
            run(fire_and_land(net))
        assert isinstance(failed.value.__cause__, TypeError) and "cannot hold nets" in str(failed.value.__cause__)
        assert tokens(net, "Shelf") == [] and tokens(net, "Seed") == [1]

    def test_a_token_without_the_protocol_is_refused_by_extend(self):
        net = NetOperations.build([Place("Shelf", object, nested=True)])
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Extend("Shelf", [object()]))
        with pytest.raises(ValueError, match="cannot hold nets"):
            Runner.drain_inbox(ctx)
        assert tokens(net, "Shelf") == []

    def test_a_bad_protocol_result_is_refused(self):
        class Liar:
            def __petritype_nets__(self):
                return {"n": 1}
        with pytest.raises(TypeError, match="dict of str to Net"):
            Place("Shelf", Liar, [Liar()], nested=True)

    def test_a_stepping_rule_needs_a_place_that_holds_nets(self):
        with pytest.raises(ValueError, match="holds no nets, so it has no stepping rule"):
            Place("Shelf", Box, stepping="passive")
        assert Place("Shelf", Box).stepping is None
        assert Place("Shelf", Box, nested=True).stepping == "inner_first", "the default"

    def test_every_net_has_its_own_net_id(self):
        a, b = build_counter([]), build_counter([])
        assert a.net_id != b.net_id and a.net_id > 0


# --- running inner nets ----------------------------------------------------------------------


class TestRunningInnerNets:

    def test_execute_net_runs_inner_nets_to_quiet(self):
        shelf = build_shelf([Box(label="a", inner=build_counter([1, 2])), Box(label="b", inner=build_counter([3]))])
        fired = run(fire_and_land(shelf, times=None))
        assert fired == 3
        a, b = tokens(shelf, "Shelf")
        assert tokens(a.inner, "High") == [2, 3] and tokens(b.inner, "High") == [4]
        assert FiringCounts.by_transition(a.inner) == {"Up": Counts(reserved=2, launched=2, landed=2)}
        assert FiringCounts.by_transition(b.inner) == {"Up": Counts(reserved=1, launched=1, landed=1)}
        # Each firing is counted by the net it fired in, and by no net around it.
        assert FiringCounts.of_net(shelf) == Counts()

    @pytest.mark.parametrize("stepping", ["outer_first", "inner_first"])
    def test_order_is_the_rule_s_then_place_token_net_order_repeated(self, stepping):
        crate = Crate(left=build_counter([1]), right=build_counter([2, 3]))
        shelf = NetOperations.build([
            Place("Seed", int, [0]),
            Transition("Own", tick, inputs=[Arcs.take("x", "Seed")], outputs=[Arcs.output("done", "Done")]),
            Place("Done", int),
            Place("Shelf", Box, [Box(label="a", inner=build_counter([1, 2]))], nested=True, stepping=stepping),
            Place("Crates", Crate, [crate], nested=True, stepping=stepping),
        ], record_events=True)
        run(fire_and_land(shelf, times=None))
        inside = [
            (at("Shelf", 2, "counter"), "Up"),
            (at("Shelf", 2, "counter"), "Up"),
            (at("Crates", 3, "left"), "Up"),
            (at("Crates", 3, "right"), "Up"),
            (at("Crates", 3, "right"), "Up"),
        ]
        own = [((), "Own")]
        # Outer first, the old default: the net's own firing first. Inner first, the
        # default: every inner net at rest before it.
        assert firings(shelf.drain_events()) == (own + inside if stepping == "outer_first" else inside + own)

    def test_the_runner_fires_inner_firings_and_quiesces_on_them(self):
        shelf = build_shelf([Box(label="a", inner=build_counter([1, 2]))])
        summary = run(Runner.run(RunContext(net=shelf)))
        assert summary.quiesced and summary.transition_counts == {}, "the firings are the inner net's"
        assert summary.counts == Counts(reserved=2, launched=2, landed=2), "and the run's, which counts every depth"
        assert FiringCounts.by_transition(tokens(shelf, "Shelf")[0].inner) == {"Up": Counts(reserved=2, launched=2, landed=2)}

    def test_the_runner_paces_inner_firings(self):
        shelf = build_shelf([Box(label="a", inner=build_counter([1, 2, 3]))])
        ctx = RunContext(net=shelf)
        counter = tokens(shelf, "Shelf")[0].inner
        first = run(Runner.run(ctx, stop_after_n_firings=2))
        assert not first.quiesced and first.counts == Counts(reserved=2, launched=2, landed=2), "what the limit counted"
        assert FiringCounts.of_net(counter) == Counts(reserved=2, launched=2, landed=2)
        second = run(Runner.run(ctx))
        assert second.quiesced and second.counts == Counts(reserved=1, launched=1, landed=1)
        assert FiringCounts.of_net(counter) == Counts(reserved=3, launched=3, landed=3)
        assert FiringCounts.of_net(shelf) == Counts()

    def test_concurrent_mode_runs_inner_nets_too(self):
        shelf = build_shelf([Box(label="a", inner=build_counter([1, 2]))])
        summary = run(Runner.run(RunContext(net=shelf, mode=ExecutionMode.CONCURRENT)))
        assert summary.quiesced and summary.counts == Counts(reserved=2, launched=2, landed=2)
        assert summary.transition_counts == {} and FiringCounts.of_net(shelf) == Counts()
        assert tokens(tokens(shelf, "Shelf")[0].inner, "High") == [2, 3]
        assert FiringCounts.by_transition(tokens(shelf, "Shelf")[0].inner) == {"Up": Counts(reserved=2, launched=2, landed=2)}

    def test_a_passive_place_leaves_its_nets_unfired_until_the_program_steps_them(self):
        """A transition function steps no net it took, so a net in a passive
        place fires only when the program steps it; ``Open`` then takes the
        box."""
        def open_box(box: Box) -> Box:
            return box

        def opening(open: bool) -> bool:
            return open

        shelf = NetOperations.build([
            Place("Shelf", Box, [Box(label="a", inner=build_counter([1, 2]))], nested=True, stepping="passive"),
            Transition(
                "Open", open_box, guard=Guards.function(opening),
                inputs=[Arcs.take("box", "Shelf")],
                outputs=[Arcs.output("opened", "Opened")],
            ),
            Place("Opened", Box, nested=True, stepping="passive"),
        ], params={"open": False}, record_events=True)
        fired = run(fire_and_land(shelf, times=None))
        assert fired == 0
        [box] = tokens(shelf, "Shelf")
        assert tokens(box.inner, "High") == []
        fired = run(fire_and_land(box.inner, times=None))
        assert fired == 2 and tokens(box.inner, "High") == [2, 3]
        NetParams.set(shelf, "open", True)
        fired = run(fire_and_land(shelf, times=None))
        assert fired == 1
        assert tokens(shelf, "Opened")[0].inner is box.inner
        # The program's inner firings reached the outer log, under the box's path at the time.
        assert firings(shelf.drain_events()) == [
            (at("Shelf", 1, "counter"), "Up"), (at("Shelf", 1, "counter"), "Up"), ((), "Open"),
        ]

    def test_the_bus_settles_its_passengers_closes_its_doors_and_only_then_departs(self):
        city = build_city()
        bus = tokens(city, "Depot")[0]
        assert (tokens(bus.cabin, "Doors Open"), tokens(bus.cabin, "Doors Closed")) == (["Front"], [])
        fired = run(until(city, InnerFiring(BUS_AT_DEPOT, "Close Doors")))
        assert [name for name in fired if isinstance(name, InnerFiring) and name.path == BUS_AT_DEPOT] == [
            InnerFiring(BUS_AT_DEPOT, name) for name in ("Sit", "Sit", "Stand", "Close Doors")
        ]
        assert fired[-2] == "Signal Depot", "the city's own word, once everyone has boarded"
        assert tokens(bus.cabin, "Departure Signal") == []
        assert tokens(city, "Platform@Depot") == []
        assert (tokens(bus.cabin, "Seats"), tokens(bus.cabin, "Standing"), tokens(bus.cabin, "Door")) == (
            ["Ada", "Bram"], ["Cato"], [],
        )
        assert (tokens(bus.cabin, "Doors Open"), tokens(bus.cabin, "Doors Closed")) == ([], ["Front"])
        run(until(city, "Depart Depot"))
        [departed] = tokens(city, "In Transit")
        assert departed.destination == "Central", "the next stop of the loop"
        assert departed is not bus and bus.destination is None, "a new token: the one taken is as it was"
        assert departed.cabin is bus.cabin, "which carries the cabin on"
        assert (tokens(bus.cabin, "Doors Open"), tokens(bus.cabin, "Doors Closed")) == ([], ["Front"]), (
            "Depart leaves the cabin as it is"
        )
        assert enabled(bus.cabin) == [], "nothing inside moves in transit: the doors are closed"
        run(until(city, "Arrive"))
        assert tokens(city, "Central") == [bus] and bus.destination is None
        # Arrive opened the doors itself, so Depart Central is not enabled.
        assert (tokens(bus.cabin, "Doors Open"), tokens(bus.cabin, "Doors Closed")) == (["Front"], [])
        assert tokens(bus.cabin, "Announcements") == ["Arrived at Central"]
        assert enabled(city) == ["Signal Harbour"], "the ferry's: a vehicle whose passengers alight is not signalled"
        assert enabled(bus.cabin) == ["Go To Door", "Go To Door From Standing"]
        assert run(steps(city, 7))[-1] == InnerFiring(BUS_AT_CENTRAL, "Clear Announcement")
        assert tokens(city, "Arrived") == ["Ada", "Bram", "Cato"]
        assert tokens(bus.cabin, "Doors Open") == ["Front"] and tokens(bus.cabin, "Announcements") == []
        assert enabled(city) == ["Board Central", "Signal Central", "Signal Harbour"], (
            "a door open and no announcement: boarding again"
        )
        assert [name for name, status in TransitionStatuses.of_net(city).items() if status.firable] == ["Board Central"], (
            "a signal has the lowest priority"
        )

    def test_the_ferry_closes_its_two_doors_one_a_firing_and_departs_once_both_are_closed(self):
        city = build_city()
        ferry = tokens(city, "Harbour")[0]
        assert (tokens(ferry.cabin, "Doors Open"), tokens(ferry.cabin, "Doors Closed")) == (["Bow", "Stern"], [])
        run(until(city, InnerFiring(FERRY_AT_HARBOUR, "Close Doors")))
        assert (tokens(ferry.cabin, "Doors Open"), tokens(ferry.cabin, "Doors Closed")) == (["Stern"], ["Bow"])
        assert "Depart Harbour" not in enabled(city), "one door still open: the ferry does not depart"
        assert tokens(ferry.cabin, "Departure Signal") == ["Close"], "one for each door that is open"
        run(until(city, InnerFiring(FERRY_AT_HARBOUR, "Close Doors")))
        assert (tokens(ferry.cabin, "Doors Open"), tokens(ferry.cabin, "Doors Closed")) == ([], ["Bow", "Stern"])
        assert run(until(city, "Arrive")).count("Depart Harbour") == 2, "the ferry, and the bus after it"
        assert tokens(city, "Airport") == [ferry]
        assert (tokens(ferry.cabin, "Doors Open"), tokens(ferry.cabin, "Doors Closed")) == (["Bow", "Stern"], [])
        assert tokens(ferry.cabin, "Announcements") == ["Arrived at Airport"]


# --- reaching inside -----------------------------------------------------------------------


class TestReachingInside:

    def test_board_alight_depart_arrive(self):
        city = build_city()
        run(until(city, "Alight Central"))
        run(until(city, "Alight Central"))
        bus = tokens(city, "Central")[0]
        assert bus.name == "Bus 1" and bus.destination is None
        assert tokens(city, "Arrived") == ["Ada", "Bram"]
        assert tokens(city, "Platform@Central") == ["Dara", "Eve"], "nobody alights onto a platform"
        assert tokens(bus.cabin, "Standing") == ["Cato"]
        assert tokens(city, "Depot") == [] and tokens(city, "In Transit") == []
        assert (tokens(bus.cabin, "Doors Open"), tokens(bus.cabin, "Doors Closed")) == (["Front"], []), "stopped"
        ferry = tokens(city, "Harbour")[0]
        assert tokens(ferry.cabin, "Upper Deck") == ["Finn", "Gwen"], "the ferry's cabin had its turns meanwhile"
        assert tokens(ferry.cabin, "Doors Open") == ["Bow", "Stern"], "and waits for the city's signal"

    def test_a_transition_function_receives_a_net_parameter_by_name(self):
        city = build_city()
        assert city.params == {"destination": None}
        NetParams.set(city, "destination", "Airport")
        run(until(city, "Depart Depot"))
        assert tokens(city, "In Transit")[0].destination == "Airport", "the override, not the loop's Central"
        run(until(city, "Arrive"))
        assert [v.name for v in tokens(city, "Airport")] == ["Bus 1"]
        NetParams.set(city, "destination", None)
        run(until(city, "Depart Airport"))
        assert ("Bus 1", "Depot") in [(v.name, v.destination) for v in tokens(city, "In Transit")], "the loop again"

    def test_net_params_are_declared_not_a_free_store(self):
        city = build_city()
        with pytest.raises(KeyError):
            NetParams.set(city, "speed", 3)
        city.drain_events()
        NetParams.set(city, "destination", "Harbour")
        assert city.drain_events() == [ParamChanged("destination")]

    def test_set_net_param_command(self):
        city = build_city()
        ctx = RunContext(net=city, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(SetParam("destination", "Harbour"))
        assert Runner.drain_inbox(ctx) == 1
        assert city.params["destination"] == "Harbour"
        ctx.inbox.put_nowait(SetParam("speed", 1))
        with pytest.raises(ValueError, match="declares no parameter"):
            Runner.drain_inbox(ctx)

    def test_a_failing_board_leaves_the_passenger_on_the_platform_and_the_cabin_as_it_was(self, monkeypatch):
        def board_then_fail(passenger: str, vehicle: Vehicle) -> PassOn[Vehicle]:
            NestedNets.put(vehicle.cabin, "Door", [passenger])
            raise RuntimeError("doors jammed")

        # The city built with this transition function for each Board, since a built transition
        # cannot be changed.
        monkeypatch.setattr(transit, "board", board_then_fail)
        city = build_city()
        depot = (tokens(city, "Depot"), list(city.place_named("Depot").token_ids))
        bus = depot[0][0]
        counter, door = bus.cabin.next_token_id, tokens(bus.cabin, "Door")
        city.drain_events()
        with pytest.raises(TransitionFailedError) as caught:
            run(step(city))  # Board Depot, the first firing from the seed
        assert caught.value.consumed["passenger"] == "Ada"
        assert tokens(city, "Platform@Depot") == ["Ada", "Bram", "Cato"]
        assert (tokens(city, "Depot"), list(city.place_named("Depot").token_ids)) == depot
        assert tokens(city, "Depot")[0] is bus, "the bus where it stood, under its id"
        assert (tokens(bus.cabin, "Door"), bus.cabin.next_token_id) == (door, counter), "the put never landed"
        assert city.drain_events() == [
            Launched(1, "Board Depot", ANY, (
                LaunchedToken("passenger", "Platform@Depot", 3, "take"), LaunchedToken("vehicle", "Depot", 1, "take"),
            )),
            Failed(1, "Board Depot", "transition_function", "RuntimeError: doors jammed", (
                ArcToken("passenger", "Platform@Depot", 3), ArcToken("vehicle", "Depot", 1),
            )),
        ], "nothing told inside the cabin"

    def test_put_and_take_check_types_and_record_events(self):
        cabin = build_cabin()
        cabin.record_events = True
        with pytest.raises(TypeError):
            NestedNets.put(cabin, "Door", [42])
        with pytest.raises(KeyError):
            NestedNets.put(cabin, "Hold", ["Ada"])
        assert NestedNets.put(cabin, "Door", ["Ada", "Bram"]) == [2, 3], "the door token, Front, seeded open, is 1"
        with pytest.raises(ValueError, match="holds 2 tokens, not 3"):
            NestedNets.take(cabin, "Door", 3)
        assert NestedNets.take(cabin, "Door") == ["Ada"]
        assert tokens(cabin, "Door") == ["Bram"] and cabin.place_named("Door").token_ids == (3,)
        assert cabin.drain_events() == [Added("Door", 2), Added("Door", 3), Removed("Door", 2)]

    @pytest.mark.parametrize("bad_count", [-1, -100, True, False, 1.5, "1"])
    def test_take_refuses_a_count_that_is_negative_or_not_an_int_and_takes_nothing(self, bad_count):
        net = NetOperations.build(
            [Place("P", int, tokens=[1, 2, 3], port=True)]
        )
        with pytest.raises(ValueError):
            NestedNets.take(net, "P", count=bad_count)
        assert net.place_named("P").tokens == [1, 2, 3]

    def test_take_of_zero_takes_nothing(self):
        net = NetOperations.build(
            [Place("P", int, tokens=[1, 2], port=True)]
        )
        assert NestedNets.take(net, "P", count=0) == []
        assert net.place_named("P").tokens == [1, 2]

    def test_a_sink_transition_fires_and_deposits_nothing(self):
        seen = []
        net = NetOperations.build([
            Place("In", int, [1, 2]),
            Transition("Drop", lambda x: seen.append(x), inputs=[Arcs.take("x", "In")]),
        ], record_events=True)
        fired = run(fire_and_land(net, times=None))
        assert fired == 2 and seen == [1, 2] and tokens(net, "In") == []
        events = net.drain_events()
        assert [(type(e), e.firing) for e in events] == [(Launched, 1), (Landed, 1), (Launched, 2), (Landed, 2)]
        assert [e.tokens for e in events if isinstance(e, Launched)] == [
            (LaunchedToken("x", "In", 1, "take"),), (LaunchedToken("x", "In", 2, "take"),),
        ]
        assert [e.produced for e in events if isinstance(e, Landed)] == [(), ()]

    def test_a_sink_transition_must_return_none(self):
        net = NetOperations.build([
            Place("In", int, [1]),
            Transition("Drop", lambda x: x, inputs=[Arcs.take("x", "In")]),
        ])
        with pytest.raises(TransitionFailedError) as caught:
            run(fire_and_land(net))
        assert "must return None" in str(caught.value.__cause__)


# --- observability through the boundary ----------------------------------------------------


class TestObservability:

    def test_the_log_names_each_inner_firing_under_the_place_its_vehicle_stood_in(self):
        city = build_city()
        assert firings(run(journey(city))) == JOURNEY

    def test_what_a_transition_function_did_inside_comes_between_its_launch_and_its_landing(self):
        city = build_city()
        assert run(step(city)) == "Board Depot"
        bus = tokens(city, "Depot")[0]
        launched, inside, landed = city.drain_events()
        assert launched == Launched(1, "Board Depot", ANY, (
            LaunchedToken("passenger", "Platform@Depot", 3, "take"), LaunchedToken("vehicle", "Depot", 1, "take"),
        ))
        assert inside == Nested(BUS_AT_DEPOT, bus.cabin.net_id, Added("Door", 2, firing=1)), (
            "id 1 is the door token, Front; the write names the firing whose transition function made it"
        )
        assert isinstance(landed, Landed)
        assert (landed.firing, landed.transition, landed.produced) == (
            1, "Board Depot", (ArcToken("vehicle", "Depot", 1),),
        ), "the bus passed on, under its id"

    def test_the_bus_keeps_its_nested_id_from_depot_to_central(self):
        """Nothing happens in the cabin in transit, and what ``Arrive`` does inside is
        told under the place the bus lands in."""
        city = build_city()
        bus, ferry = tokens(city, "Depot")[0], tokens(city, "Harbour")[0]
        run(until(city, "Alight Central"))
        events = city.drain_events()
        assert {e.nested_id for e in events if isinstance(e, Nested)} == {bus.cabin.net_id, ferry.cabin.net_id}
        assert {e.path for e in events if isinstance(e, Nested) and e.nested_id == bus.cabin.net_id} == {
            BUS_AT_DEPOT, BUS_AT_CENTRAL,
        }
        assert NestedNets.find(city, bus.cabin.net_id) == (BUS_AT_CENTRAL, bus.cabin)
        assert NestedNets.resolve(city, BUS_AT_CENTRAL) is bus.cabin
        with pytest.raises(LookupError, match="no token 1 in 'Depot'"):
            NestedNets.resolve(city, BUS_AT_DEPOT)

    def test_inner_events_are_wrapped_once_whatever_the_depth(self):
        inner = build_counter([1])
        middle = NetOperations.build([
            Place("Shelf", Box, [Box(label="m", inner=inner)], nested=True),
        ])
        outer = build_shelf([Box(label="o", inner=middle)])
        run(fire_and_land(outer, times=None))
        two_down = (PathStep("Shelf", 1, "counter"), PathStep("Shelf", 1, "counter"))
        assert (outer.last_landed, middle.last_landed, inner.last_landed) == (None, None, "Up"), (
            "a firing inside is named by the net it landed in alone"
        )
        events = outer.drain_events()
        fired = [e for e in events if isinstance(e, Nested) and isinstance(e.event, (Launched, Landed, Failed))]
        assert [(type(e.event), e.event.firing, e.event.transition) for e in fired] == [
            (Launched, 1, "Up"), (Landed, 1, "Up"),
        ], "one firing, told at both its moments"
        assert [e.path for e in fired] == [two_down, two_down]
        assert [e.nested_id for e in fired] == [inner.net_id, inner.net_id]
        assert not any(isinstance(e.event, Nested) for e in events if isinstance(e, Nested))

    def test_inner_events_are_kept_when_the_token_is_consumed(self):
        """The firing that drops a nested token drains its events first."""
        def crush(box: Box) -> None:
            return None

        def crushing(crush: bool) -> bool:
            return crush

        # Outer first, so that the crush comes before the counter can count the 5;
        # declared exposed, so that the program reaches the counter's port.
        shelf = NetOperations.build([
            Place("Shelf", Box, [Box(label="a", inner=build_counter([1]))], nested=True, stepping="outer_first"),
            Transition("Crush", crush, guard=Guards.function(crushing), inputs=[Arcs.take("box", "Shelf")]),
        ], params={"crush": False}, record_events=True, exposed=True)
        box = tokens(shelf, "Shelf")[0]
        run(fire_and_land(shelf, times=None))  # the inner Up fires
        assert FiringCounts.by_transition(box.inner) == {"Up": Counts(reserved=1, launched=1, landed=1)}
        NetParams.set(shelf, "crush", True)
        NestedNets.put(box.inner, "Low", [5])  # an undrained inner event right before the crush
        run(fire_and_land(shelf, times=None))
        assert tokens(shelf, "Shelf") == []
        events = shelf.drain_events()
        assert Nested(at("Shelf", 1, "counter"), box.inner.net_id, Added("Low", 3)) in events
        assert [(type(e), e.firing, e.transition) for e in events if isinstance(e, (Launched, Landed, Failed))] == [
            (Launched, 1, "Crush"), (Landed, 1, "Crush"),
        ]

    def test_inner_nets_record_exactly_when_the_outer_does(self):
        shelf = build_shelf([Box(label="a", inner=build_counter([1]))], record_events=False)
        run(fire_and_land(shelf, times=None))
        assert shelf.drain_events() == []
        box = tokens(shelf, "Shelf")[0]
        assert box.inner.record_events is False and box.inner.drain_events() == []

    def test_drain_events_gathers_what_inner_nets_recorded_on_their_own(self):
        shelf = build_shelf([Box(label="a", inner=build_counter([]))], exposed=True)
        box = tokens(shelf, "Shelf")[0]
        NestedNets.put(box.inner, "Low", [7])
        assert shelf.drain_events() == [Nested(at("Shelf", 1, "counter"), box.inner.net_id, Added("Low", 1))]
        assert shelf.drain_events() == []


# --- the journey: the transit city runs its own process ---------------------------------------


def _policy(policy: str) -> Net:
    """The city of ``build_city``, it and every cabin built with a tie-break:
    ``first_declared`` (the default), ``last_declared``, ``round_robin``, or,
    ``random:<seed>``, one of the three for each net, chosen at random from the seed.
    A net's tie-break and selector are fixed when it is built, so
    each cabin is built again from its nodes with its own, and a choice at random at
    each step is not to be had here."""
    rng = random.Random(int(policy.split(":")[1])) if policy.startswith("random:") else None

    def chosen() -> str:
        return rng.choice(("first_declared", "last_declared", "round_robin")) if rng else policy

    def rebuilt(net: Net) -> Net:
        return NetOperations.build(
            [*(deepcopy(place) for place in net.places), *net.transitions], tie_break=chosen(), params=dict(net.params), template=net.template,
            exposed=net.exposed, record_events=net.record_events, real_time_limit=net.real_time_limit,
        )

    return NetOperations.build(
        transit.city_nodes_and_arcs(
            vehicles={
                "Depot": [Vehicle(name="Bus 1", kind="Bus", cabin=rebuilt(build_cabin(seats=2)))],
                "Harbour": [Vehicle(name="Ferry 1", kind="Ferry", cabin=rebuilt(transit.build_deck()))],
            },
            waiting={stop: list(queue) for stop, queue in WAITING.items()},
        ),
        params={"destination": None}, record_events=True, tie_break=chosen(),
    )


class TestTheJourney:

    @pytest.mark.parametrize("policy", ["first_declared", "last_declared", "round_robin", "random:1", "random:2", "random:3"])
    def test_plain_stepping_delivers_every_passenger_to_arrived(self, policy):
        city = _policy(policy)
        if not policy.startswith("random:"):
            assert {net.tie_break for net in (city, *(inner for _step, inner in NestedNets.walk(city)))} == {policy}
        events = run(journey(city, budget=100))
        assert everyone_arrived(city), f"{len(tokens(city, 'Arrived'))} arrived within the budget"
        assert sorted(tokens(city, "Arrived")) == sorted(PASSENGERS)
        assert len(firings(events)) <= 55, "50 and a signal for each departure"
        if policy == "first_declared":
            assert tokens(city, "Arrived") == list(PASSENGERS) and len(firings(events)) == 48

    def test_the_vehicles_keep_going_round_once_everyone_has_arrived(self):
        city = build_city()
        run(journey(city))
        fired = run(steps(city, 40))
        assert None not in fired, "no futile end: the vehicles circulate, empty"
        assert {name for name in fired if isinstance(name, str) and name.startswith("Depart ")} >= {
            "Depart Airport", "Depart Depot",
        }
        assert tokens(city, "Arrived") == list(PASSENGERS)

    def test_no_passenger_alights_where_they_boarded_or_returns_to_a_platform(self):
        boarded_at = {passenger: stop for stop, queue in WAITING.items() for passenger in queue}
        city = build_city()
        platforms = [f"Platform@{stop}" for stop in WAITING]
        alighted_at = {}
        while not everyone_arrived(city):
            before = {place: len(tokens(city, place)) for place in platforms}
            fired = run(step(city))
            assert fired is not None and len(alighted_at) <= len(PASSENGERS)
            assert all(len(tokens(city, place)) <= before[place] for place in platforms), f"{fired} refilled a platform"
            if isinstance(fired, str) and fired.startswith("Alight "):
                alighted_at[tokens(city, "Arrived")[-1]] = fired.removeprefix("Alight ")
        assert set(alighted_at) == set(PASSENGERS)
        assert all(alighted_at[p] != boarded_at[p] for p in PASSENGERS), alighted_at
        assert alighted_at == {"Ada": "Central", "Bram": "Central", "Cato": "Central", "Dara": "Harbour",
                               "Eve": "Harbour", "Finn": "Airport", "Gwen": "Airport"}


# --- the visualiser: marking tokens that hold nets ------------------------------------------


class TestSummary:

    def test_a_nested_token_is_summarised_by_its_fields_and_inner_counts(self):
        city = build_city()
        # Two passengers boarded by the city's own Board Depot, the cabin being inside
        # the encapsulated city, where the program puts nothing.
        assert run(steps(city, 3)) == ["Board Depot", InnerFiring(BUS_AT_DEPOT, "Sit"), "Board Depot"]
        bus = tokens(city, "Depot")[0]
        # Three: the two passengers and the door token, Front.
        assert NestedNets.summary(bus) == "Vehicle(name='Bus 1', kind='Bus', destination=None) \u2282 cabin: 3"
        assert NestedNets.summary(bus, maximum_length=20) == "Vehicle(name='Bus 1'..."
        assert NestedNets.summary(build_counter([1, 2])) == "net: 2"
        assert NestedNets.summary(Crate(left=build_counter([1]), right=build_counter([]))) == "Crate() \u2282 left: 1, right: 0"
        assert NestedNets.holds_nets(bus) and not NestedNets.holds_nets("Ada")

    def test_the_graphviz_label_marks_nested_tokens(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel
        city = build_city()
        label = NodeLabel.default_place(city.place_named("Depot"))
        assert label.splitlines()[2] == "Vehicle(name='Bus 1', kind='Bus', destination=None) \u2282 cabin: 1"
        assert NodeLabel.default_token_summariser("Ada") == "Ada"


# --- depth two --------------------------------------------------------------------------


class Passenger(BaseModel):
    name: str
    luggage: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"luggage": self.luggage}


class Bus(BaseModel):
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


def unpack(item: str) -> str:
    return item


class TestDepthTwo:

    def build(self):
        luggage = NetOperations.build([
            Place("Packed", str, ["socks", "book"]),
            Transition(
                "Unpack", unpack,
                inputs=[Arcs.take("item", "Packed")],
                outputs=[Arcs.output("unpacked", "Unpacked")],
            ),
            Place("Unpacked", str),
        ])
        cabin = NetOperations.build([
            Place("Door", Passenger, [Passenger(name="Ada", luggage=luggage)], nested=True),
        ])
        return NetOperations.build([
            Place("Station", Bus, [Bus(cabin=cabin)], nested=True),
        ], record_events=True), luggage

    def test_a_passenger_carrying_luggage_unpacks_two_levels_down(self):
        station, luggage = self.build()
        fired = run(fire_and_land(station, times=None))
        assert fired == 2 and tokens(luggage, "Unpacked") == ["socks", "book"]
        two_down = (PathStep("Station", 1, "cabin"), PathStep("Door", 1, "luggage"))
        assert FiringCounts.by_transition(luggage) == {"Unpack": Counts(reserved=2, launched=2, landed=2)}
        cabin = tokens(station, "Station")[0].cabin
        assert FiringCounts.of_net(station) == Counts() and FiringCounts.of_net(cabin) == Counts()
        events = [e for e in station.drain_events() if isinstance(e, Nested)]
        assert {e.path for e in events} == {two_down}
        assert {e.nested_id for e in events} == {luggage.net_id}
        assert NestedNets.resolve(station, two_down) is luggage
        assert NestedNets.find(station, luggage.net_id)[0] == two_down

    def test_resolve_names_the_failing_step(self):
        station, _ = self.build()
        with pytest.raises(LookupError, match="no nested place 'Lobby'"):
            NestedNets.resolve(station, at("Lobby", 1))
        with pytest.raises(LookupError, match="holds no net named 'boot'"):
            NestedNets.resolve(station, at("Station", 1, "boot"))
        with pytest.raises(LookupError, match="a path is a sequence of PathStep values"):
            NestedNets.resolve(station, (("Station", 1, "cabin"),))
        assert NestedNets.resolve(station, ()) is station, "the empty path: the net itself"
        assert NestedNets.find(station, 10 ** 9) is None
