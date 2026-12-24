"""A token that carries a net, along an arc that takes or reads.

A transition function is handed a copy of the token that shares its nets: the
token's own data is handed like any token's, and only the net it carries is shared,
never copied. A changed copy is returned as a new token, which carries the net on
under a new id; a ``PassOn`` of a copy is compared as for any token, and of a copy
carrying another net is refused. A net lands in at most one token per firing, and
never one still resting in a place.

What a transition function that took the token writes at the ports of its net lands
with its firing, all or nothing with its outputs, in the order written; the
transition function does not see its own writes, and a failed firing, wherever it
fails, leaves the net as it was. A taken token is moved into a port by passing it
on there, and takes an id of that net. A transition function that only read the
token only reads the net, so a read arc reaches no port, and no transition function
fires or steps a net it took or read."""

import asyncio
import inspect
from typing import Any, Optional

import pytest
from pydantic import BaseModel

from petritype import PassOn, Results, petri_net
from petritype.core.events import Added, Landed, Launched, Nested, Port, Removed
from petritype.core.net_components import (
    Arcs,
    EncapsulatedNetError,
    HeldByFiringError,
    Net,
    NetOperations,
    NetParams,
    NestedNets,
    Place,
    Reach,
    SubnetPlace,
    Transition,
    TransitionFailedError,
    UndeclaredReachError,
)
from petritype.core.serialisation import NetJson
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, Extend, RunContext, Runner, SetTokens
from firing_helpers import fire_and_land, fire_one, run_one
from saved_form_helpers import saved_form


HOW = ["execute_net", "sequential", "concurrent"]


async def fire(net: Net, how: str) -> None:
    """One firing of ``net``'s own, by ``execute_net`` or a ``Runner`` mode."""
    if how == "execute_net":
        await fire_and_land(net, times=1)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)), stop_after_n_firings=1)


def fails(net: Net, how: str = "execute_net") -> TransitionFailedError:
    with pytest.raises(TransitionFailedError) as failed:
        asyncio.run(fire(net, how))
    return failed.value


def tokens(net: Net, place: Any) -> list:
    return list(net.place(place).tokens)


def ids(net: Net, place: Any) -> list[int]:
    return list(net.place(place).token_ids)


class Passenger(BaseModel):
    name: str
    bags: list[str] = []


class Vehicle(BaseModel):
    name: str
    destination: Optional[str] = None
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


class Cart:
    """Carries a net and is neither frozen nor comparable."""

    def __init__(self, net: Net) -> None:
        self.net = net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"net": self.net}


def sit(passenger: str) -> str:
    return passenger


def cabin(*seated: str, door: tuple[str, ...] = (), exposed: bool = False, engine: bool = False) -> Net:
    """A cabin: ``Door`` and ``Seats``, its ports, a private ``Log`` and ``Sit``, from
    the door to a seat; with ``engine``, a subnet place holding a cabin with Finn at
    its door."""
    return NetOperations.build([
        Place("Door", str, list(door), port=True),
        Place("Seats", str, list(seated), port=True),
        Place("Log", str),
        *([SubnetPlace("Engine", cabin(door=("Finn",)))] if engine else []),
        Transition("Sit", sit, inputs=[Arcs.take("passenger", "Door")], outputs=[Arcs.output("seats", "Seats")]),
    ], exposed=exposed, params={"speed": 1})


def bus(*seated: str, **settings) -> Vehicle:
    return Vehicle(name="Bus", cabin=cabin(*seated, **settings))


def changed(place: str) -> Reach:
    """A place a transition function may put any number into and remove any number from."""
    return Arcs.reach(place, at_most="any", removes_at_most="any")


# The places ``Depart`` reaches unless a test says otherwise.
DOOR_AND_SEATS = (changed("Door"), changed("Seats"))


def city(function, *, does: str = "take", reaches=DOOR_AND_SEATS, vehicle: Optional[Vehicle] = None,
         platform=(), spare: Optional[Vehicle] = None, out: bool = True, record_events: bool = False,
         passes_on: Optional[str] = None) -> Net:
    """``Depot`` to ``Away`` by ``Depart``, which takes the vehicle at the depot,
    reaching ``reaches``, or reads it, with the passengers on ``Platform`` and a
    vehicle in ``Spare`` that it reads. Every place of vehicles is passive, so no
    cabin fires on its own. The arc to ``Away`` passes on what input arc
    ``passes_on`` took when it is given."""
    inputs = [Arcs.take("vehicle", "Depot", reaches=reaches) if does == "take" else Arcs.read("vehicle", "Depot")]
    if platform:
        inputs.append(Arcs.take("passenger", "Platform"))
    if spare is not None:
        inputs.append(Arcs.read("spare", "Spare"))
    return NetOperations.build([
        Place("Depot", Vehicle, [vehicle or bus("Ada")], nested=True, stepping="passive"),
        Place("Away", Vehicle, nested=True, stepping="passive"),
        Place("Platform", str, list(platform)),
        Place("Spare", Vehicle, [spare] if spare is not None else [], nested=True, stepping="passive"),
        Transition(
            "Depart", function, inputs=inputs, outputs=[Arcs.output("away", "Away", passes_on=passes_on)] if out else [],
        ),
    ], record_events=record_events)


def as_it_stood(vehicle: Vehicle) -> tuple:
    """A vehicle's own data and its cabin's marking and ids."""
    places = [place for place in vehicle.cabin.places if isinstance(place, Place)]
    return (
        vehicle.name, vehicle.destination, vehicle.cabin.net_id, vehicle.cabin.next_token_id,
        [(place.name, list(place.tokens), list(place.token_ids)) for place in places],
    )


# --- the copy a transition function is handed ------------------------------------------------------------


class TestACarrierIsHandedACopyThatSharesItsNet:

    @pytest.mark.parametrize("does", ["take", "read"])
    def test_the_token_is_a_copy_and_its_net_is_the_very_net(self, does):
        seen = []

        def look(vehicle: Vehicle) -> None:
            seen.append(vehicle)

        net = city(look, does=does, out=False)
        [original] = tokens(net, "Depot")
        asyncio.run(fire(net, "execute_net"))
        [handed] = seen
        assert handed is not original and handed == original
        assert handed.cabin is original.cabin

    @pytest.mark.parametrize("how", HOW)
    def test_a_changed_copy_lands_as_a_new_token_that_carries_the_net_on(self, how):
        def depart(vehicle: Vehicle) -> Vehicle:
            vehicle.destination = "Harbour"
            return vehicle

        net = city(depart)
        [original], [old_id] = tokens(net, "Depot"), ids(net, "Depot")
        net_id = original.cabin.net_id
        asyncio.run(fire(net, how))
        [landed], [new_id] = tokens(net, "Away"), ids(net, "Away")
        assert landed is not original and new_id != old_id, "a new token, under a new id"
        assert landed.destination == "Harbour" and original.destination is None
        assert landed.cabin is original.cabin and landed.cabin.net_id == net_id, "the net carried on"
        assert tokens(net, "Depot") == []

    @pytest.mark.parametrize("how", HOW)
    def test_an_unchanged_copy_passed_on_lands_the_token_itself_with_its_id(self, how):
        handed = []

        def depart(vehicle: Vehicle) -> PassOn[Vehicle]:
            handed.append(vehicle)
            return PassOn(vehicle)

        net = city(depart, passes_on="vehicle")
        [original], [old_id] = tokens(net, "Depot"), ids(net, "Depot")
        asyncio.run(fire(net, how))
        assert handed[0] is not original, "the transition function passed on its copy"
        assert tokens(net, "Away")[0] is original and ids(net, "Away") == [old_id]

    @pytest.mark.parametrize("how", HOW)
    def test_a_changed_copy_passed_on_fails_and_the_token_is_exactly_as_it_was(self, how):
        def depart(vehicle: Vehicle) -> PassOn[Vehicle]:
            vehicle.destination = "Harbour"
            NestedNets.put(vehicle.cabin, "Door", ["Bram"])
            return PassOn(vehicle)

        net = city(depart, passes_on="vehicle")
        [original], before = tokens(net, "Depot"), as_it_stood(tokens(net, "Depot")[0])
        failed = fails(net, how)
        assert "changed" in str(failed.__cause__)
        assert tokens(net, "Depot") == [original] and tokens(net, "Depot")[0] is original
        assert as_it_stood(original) == before and tokens(net, "Away") == []

    def test_comparing_a_copy_passed_on_never_compares_its_net(self, monkeypatch):
        handed = []

        def refuse(self: Net, other: object) -> bool:
            raise AssertionError("a net was compared")

        def depart(vehicle: Vehicle) -> PassOn[Vehicle]:
            handed.append(vehicle)
            return PassOn(vehicle)

        net = city(depart, passes_on="vehicle")
        [original] = tokens(net, "Depot")
        monkeypatch.setattr(Net, "__eq__", refuse)
        asyncio.run(fire(net, "execute_net"))
        assert handed[0] is not original and tokens(net, "Away")[0] is original, "compared, and not the nets"

    @pytest.mark.parametrize("how", HOW)
    def test_a_copy_that_carries_another_net_is_refused_when_passed_on(self, how):
        def swap(vehicle: Vehicle) -> PassOn[Vehicle]:
            vehicle.cabin = cabin("Zed")
            return PassOn(vehicle)

        net = city(swap, passes_on="vehicle")
        [original], before = tokens(net, "Depot"), as_it_stood(tokens(net, "Depot")[0])
        failed = fails(net, how)
        assert "carries another net" in str(failed.__cause__)
        assert tokens(net, "Depot")[0] is original and as_it_stood(original) == before

    def test_a_copy_that_carries_a_net_the_transition_function_built_lands_as_a_new_token(self):
        def refit(vehicle: Vehicle) -> Vehicle:
            vehicle.cabin = cabin("Zed")
            return vehicle

        net = city(refit)
        [original] = tokens(net, "Depot")
        asyncio.run(fire(net, "execute_net"))
        [landed] = tokens(net, "Away")
        assert landed.cabin is not original.cabin and tokens(landed.cabin, "Seats") == ["Zed"]

    def test_a_carrier_neither_frozen_nor_comparable_cannot_be_passed_on(self):
        def keep(cart: Cart) -> PassOn:
            return PassOn(cart)

        net = NetOperations.build([
            Place("A", Cart, [Cart(cabin())], nested=True),
            Place("B", Cart, nested=True),
            Transition(
                "Move", keep, inputs=[Arcs.take("cart", "A")], outputs=[Arcs.output("b", "B", passes_on="cart")],
            ),
        ])
        [cart] = tokens(net, "A")
        failed = fails(net)
        assert "Define __eq__" in str(failed.__cause__) and tokens(net, "A")[0] is cart

        def annotated(cart: Cart) -> PassOn[Cart]:
            return PassOn(cart)

        with pytest.raises(TypeError, match="Define __eq__"):
            NetOperations.build([
                Place("A", Cart, nested=True), Place("B", Cart, nested=True),
                Transition(
                    "Move", annotated, inputs=[Arcs.take("cart", "A")],
                    outputs=[Arcs.output("b", "B", passes_on="cart")],
                ),
            ])


class TestANetLandsOnceAndNeverFromAPlace:

    def test_the_net_of_a_token_read_cannot_be_carried_on(self):
        def borrow(vehicle: Vehicle, spare: Vehicle) -> Vehicle:
            return Vehicle(name="Hybrid", cabin=spare.cabin)

        spare = bus("Cato")
        net = city(borrow, spare=spare)
        [original] = tokens(net, "Depot")
        failed = fails(net)
        assert "rests in a place" in str(failed.__cause__)
        assert tokens(net, "Depot")[0] is original and tokens(net, "Spare") == [spare] and tokens(net, "Away") == []

    def test_a_net_resting_in_a_place_the_firing_never_touched_cannot_be_carried_on(self):
        elsewhere = NetOperations.build([Place("Parked", Vehicle, [bus("Dara")], nested=True)])
        [parked] = tokens(elsewhere, "Parked")

        def steal(vehicle: Vehicle) -> Vehicle:
            return Vehicle(name="Stolen", cabin=parked.cabin)

        net = city(steal)
        failed = fails(net)
        assert "rests in a place" in str(failed.__cause__) and tokens(elsewhere, "Parked") == [parked]

    @pytest.mark.parametrize("result", ["passed on and new", "two new tokens"])
    def test_a_net_lands_in_at_most_one_token(self, result):
        def twice(vehicle: Vehicle) -> Results:
            again = Vehicle(name="Twin", cabin=vehicle.cabin)
            first = PassOn(vehicle) if result == "passed on and new" else vehicle
            return Results(away=first, parked=again)

        net = NetOperations.build([
            Place("Depot", Vehicle, [bus("Ada")], nested=True),
            Place("Away", Vehicle, nested=True),
            Place("Parked", Vehicle, nested=True),
            Transition("Depart", twice, inputs=[Arcs.take("vehicle", "Depot")],
                       outputs=[
                           Arcs.output("away", "Away", passes_on="vehicle" if result == "passed on and new" else None),
                           Arcs.output("parked", "Parked"),
                       ]),
        ])
        [original] = tokens(net, "Depot")
        failed = fails(net)
        assert "at most one token" in str(failed.__cause__)
        assert tokens(net, "Depot")[0] is original and tokens(net, "Away") == tokens(net, "Parked") == []


# --- writes land with the firing ------------------------------------------------------------------------


class TestWritesLandWithTheFiring:

    @pytest.mark.parametrize("how", HOW)
    def test_a_put_and_a_removal_land_as_the_firing_lands_and_the_transition_function_does_not_see_them(self, how):
        seen = {}

        def board(vehicle: Vehicle) -> PassOn[Vehicle]:
            put = NestedNets.put(vehicle.cabin, "Door", ["Bram"])
            removed = NestedNets.take(vehicle.cabin, "Seats")
            seen.update(put=put, removed=removed, door=tokens(vehicle.cabin, "Door"),
                        seats=tokens(vehicle.cabin, "Seats"))
            return PassOn(vehicle)

        net = city(board, passes_on="vehicle")
        [vehicle] = tokens(net, "Depot")
        [ada] = ids(vehicle.cabin, "Seats")
        counter = vehicle.cabin.next_token_id
        asyncio.run(fire(net, how))
        assert seen == {"put": [], "removed": ["Ada"], "door": [], "seats": ["Ada"]}, "the transition function sees none of it"
        assert tokens(vehicle.cabin, "Door") == ["Bram"] and tokens(vehicle.cabin, "Seats") == []
        assert ids(vehicle.cabin, "Door") == [counter] and ada not in ids(vehicle.cabin, "Door")

    @pytest.mark.parametrize("lands", [True, False], ids=["lands", "fails"])
    def test_the_net_tells_its_writes_in_the_order_made_as_the_firing_lands_and_a_failed_one_none(self, lands):
        def board(vehicle: Vehicle) -> PassOn[Vehicle]:
            NestedNets.take(vehicle.cabin, "Seats")
            NestedNets.put(vehicle.cabin, "Door", ["Bram", "Cato"])
            if not lands:
                raise RuntimeError("after the writes")
            return PassOn(vehicle)

        net = city(board, record_events=True, passes_on="vehicle")
        [vehicle] = tokens(net, "Depot")
        [ada] = ids(vehicle.cabin, "Seats")
        counter = vehicle.cabin.next_token_id
        net.drain_events()
        if not lands:
            fails(net)
            assert [type(event).__name__ for event in net.drain_events()] == ["Launched", "Failed"]
            return
        asyncio.run(fire(net, "execute_net"))
        events = net.drain_events()
        inner = [event.event for event in events if isinstance(event, Nested)]
        firing = events[0].firing
        assert inner == [Removed("Seats", ada, firing), Added("Door", counter, firing), Added("Door", counter + 1, firing)]
        assert isinstance(events[0], Launched) and isinstance(events[-1], Landed)
        assert firing == events[-1].firing, "each write names the firing whose landing follows"
        assert all(isinstance(event, Nested) for event in events[1:-1]), "told between its launch and its landing"

    def test_a_removal_hands_copies_and_a_second_removal_of_a_token_is_refused(self):
        rider = Passenger(name="Ada", bags=["red"])
        caught = []

        def unload(vehicle: Vehicle) -> PassOn[Vehicle]:
            [handed] = NestedNets.take(vehicle.cabin, "Riders")
            assert handed is not rider and handed == rider
            handed.bags.append("blue")
            try:
                NestedNets.take(vehicle.cabin, "Riders")
            except ValueError as error:
                caught.append(error)
            return PassOn(vehicle)

        car = NetOperations.build([Place("Riders", Passenger, [rider], port=True)])
        net = city(unload, vehicle=Vehicle(name="Car", cabin=car), reaches=(changed("Riders"),), passes_on="vehicle")
        failed = fails(net)
        assert "this transition function removed token 1 of place 'Riders' already" in str(caught[0]) and failed.__cause__ is caught[0], "fails though caught"
        assert tokens(car, "Riders") == [rider] and rider.bags == ["red"]

    @pytest.mark.parametrize("command", ["Extend", "SetTokens"])
    def test_the_runtime_s_commands_from_a_taker_land_with_the_firing(self, command):
        seen = []

        def command_it(vehicle: Vehicle) -> PassOn[Vehicle]:
            ctx = RunContext(net=vehicle.cabin, inbox=asyncio.Queue(), strict=True)
            ctx.inbox.put_nowait(Extend("Seats", ["Bram"]) if command == "Extend" else SetTokens("Seats", ["Bram"]))
            Runner.drain_inbox(ctx)
            seen.append(tokens(vehicle.cabin, "Seats"))
            return PassOn(vehicle)

        net = city(command_it, passes_on="vehicle")
        [vehicle] = tokens(net, "Depot")
        asyncio.run(fire(net, "execute_net"))
        assert seen == [["Ada"]]
        assert tokens(vehicle.cabin, "Seats") == (["Ada", "Bram"] if command == "Extend" else ["Bram"])

    def test_a_put_of_a_passon_lands_nowhere_but_in_a_net_taken_with_its_token(self):
        parcel_net = cabin()
        with pytest.raises(ValueError, match="PassOn"):
            NestedNets.put(parcel_net, "Door", [PassOn("Ada")])
        assert tokens(parcel_net, "Door") == []


class TestATakenTokenIsMovedIntoAPortByPassingItOn:

    @pytest.mark.parametrize("how", HOW)
    def test_a_taken_token_takes_an_id_of_the_net_it_moves_into(self, how):
        def board(vehicle: Vehicle, passenger: str) -> PassOn[Vehicle]:
            NestedNets.put(vehicle.cabin, "Door", [PassOn(passenger)])
            return PassOn(vehicle)

        net = city(
            board, platform=("Bram",), passes_on="vehicle",
            reaches=(Arcs.reach("Door", passes_on="passenger"), "Seats"),
        )
        [vehicle] = tokens(net, "Depot")
        counter = vehicle.cabin.next_token_id
        asyncio.run(fire(net, how))
        assert tokens(vehicle.cabin, "Door") == ["Bram"] and ids(vehicle.cabin, "Door") == [counter]
        assert tokens(net, "Platform") == []

    def test_a_token_passed_on_into_a_port_and_along_an_output_fails(self):
        def twice(vehicle: Vehicle, passenger: str) -> Results:
            NestedNets.put(vehicle.cabin, "Door", [PassOn(passenger)])
            return Results(away=PassOn(vehicle), platform=PassOn(passenger))

        net = NetOperations.build([
            Place("Depot", Vehicle, [bus("Ada")], nested=True, stepping="passive"),
            Place("Away", Vehicle, nested=True, stepping="passive"),
            Place("Platform", str, ["Bram"]),
            Transition("Depart", twice, inputs=[Arcs.take("vehicle", "Depot",
                                                          reaches=(Arcs.reach("Door", passes_on="passenger"),)),
                                                Arcs.take("passenger", "Platform")],
                       outputs=[Arcs.output("away", "Away", passes_on="vehicle"),
                                Arcs.output("platform", "Platform", passes_on="passenger")]),
        ])
        [vehicle] = tokens(net, "Depot")
        failed = fails(net)
        assert "a second time" in str(failed.__cause__)
        assert tokens(vehicle.cabin, "Door") == [] and tokens(net, "Platform") == ["Bram"]


# --- a failed firing leaves the net as it was -----------------------------------------------------------------


def garage() -> Net:
    return NetOperations.build([Place("Bays", Net, [], nested=True, port=True)])


def parking(as_new: bool, seen: Optional[list] = None):
    """A transition function that moves the bus, a net taken from the road, into
    a bay of the garage, passed on or as a new token that carries its net on, and
    adds what it then sees in the bays to ``seen``."""
    def park_it(bus_net: Net, garage_net: Net) -> Results:
        NestedNets.put(garage_net, "Bays", [bus_net if as_new else PassOn(bus_net)])
        if seen is not None:
            seen.append(tokens(garage_net, "Bays"))
        return Results(garage=PassOn(garage_net))
    return park_it


park, park_as_new = parking(as_new=False), parking(as_new=True)


def failing(park_it):
    def park_and_fail(bus_net: Net, garage_net: Net) -> Results:
        park_it(bus_net, garage_net)
        raise RuntimeError("after the put")
    return park_and_fail


def landing_badly(park_it):
    def park_and_land_badly(bus_net: Net, garage_net: Net) -> Results:
        park_it(bus_net, garage_net)
        return Results(garage=PassOn(garage_net), road=42)
    return park_and_land_badly


def road(function, passed_on: bool = True) -> Net:
    """The road and a garage, ``Park`` reaching the garage's ``Bays``: passing the
    bus on there, or, unless ``passed_on``, putting new tokens there."""
    bays = Arcs.reach("Bays", passes_on="bus_net") if passed_on else "Bays"
    return NetOperations.build([
        Place("Road", Net, [cabin("Ada")], nested=True, stepping="passive"),
        Place("Garages", Net, [garage()], nested=True, stepping="passive"),
        Transition("Park", function,
                   inputs=[Arcs.take("bus_net", "Road"), Arcs.take("garage_net", "Garages", reaches=(bays,))],
                   outputs=[
                       Arcs.output("garage", "Garages", passes_on="garage_net"),
                       Arcs.output("road", "Road", at_least=0, at_most=1),
                   ]),
    ])


@petri_net(name="road-and-garage", description="A bus parked in a bay of a garage")
def road_and_garage_failing() -> Net:
    return road(failing(park_as_new), passed_on=False)


def through_the_runner(factory, name: str) -> tuple[Net, list[dict]]:
    """Load ``name`` in a protocol runner, fire it once and wait for the firing to end,
    and give its net and the fire's lines."""
    async def run() -> tuple[Net, list[dict]]:
        owner = Owner(Registry.from_factories([factory]))
        lines = []
        for number, (method, params) in enumerate([("load", {"net": name}), ("fire", {"wait": True})], start=1):
            out = await owner.handle({"id": str(number), "method": method, "params": params})
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
        return owner._loaded.outer.net, lines

    return asyncio.run(run())


WRITES = {
    "a put": lambda vehicle, passenger: NestedNets.put(vehicle.cabin, "Door", ["Bram"]),
    "a removal": lambda vehicle, passenger: NestedNets.take(vehicle.cabin, "Seats"),
    "a taken token moved in": lambda vehicle, passenger: NestedNets.put(vehicle.cabin, "Door", [PassOn(passenger)]),
}


class TestAFailedFiringLeavesTheNetAsItWas:

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("write", WRITES)
    @pytest.mark.parametrize("failure", ["the transition function raises", "an output does not fit"])
    def test_a_write_and_then_a_failure(self, how, write, failure):
        def board(vehicle: Vehicle, passenger: str):
            vehicle.destination = "Harbour"
            WRITES[write](vehicle, passenger)
            if failure == "the transition function raises":
                raise RuntimeError("after the write")
            return Results(away=vehicle, platform=42)

        net = NetOperations.build([
            Place("Depot", Vehicle, [bus("Ada")], nested=True, stepping="passive"),
            Place("Away", Vehicle, nested=True, stepping="passive"),
            Place("Platform", str, ["Bram"]),
            Transition("Board", board, inputs=[Arcs.take("vehicle", "Depot", reaches=("Door", "Seats")),
                                               Arcs.take("passenger", "Platform")],
                       outputs=[Arcs.output("away", "Away"), Arcs.output("platform", "Platform")]),
        ])
        [vehicle], before = tokens(net, "Depot"), as_it_stood(tokens(net, "Depot")[0])
        platform = list(zip(tokens(net, "Platform"), ids(net, "Platform")))
        fails(net, how)
        assert tokens(net, "Depot")[0] is vehicle and as_it_stood(vehicle) == before
        assert list(zip(tokens(net, "Platform"), ids(net, "Platform"))) == platform and tokens(net, "Away") == []

    def test_one_bad_write_cancels_the_outputs(self):
        def board(vehicle: Vehicle, passenger: str) -> Results:
            NestedNets.put(vehicle.cabin, "Door", ["Cato", PassOn("Zed")])
            return Results(away=vehicle, platform=PassOn(passenger))

        net = NetOperations.build([
            Place("Depot", Vehicle, [bus("Ada")], nested=True, stepping="passive"),
            Place("Away", Vehicle, nested=True, stepping="passive"),
            Place("Platform", str, ["Bram"]),
            Transition("Board", board, inputs=[Arcs.take("vehicle", "Depot", reaches=("Door",)),
                                               Arcs.take("passenger", "Platform")],
                       outputs=[Arcs.output("away", "Away"),
                                Arcs.output("platform", "Platform", passes_on="passenger")]),
        ])
        [vehicle], before = tokens(net, "Depot"), as_it_stood(tokens(net, "Depot")[0])
        failed = fails(net)
        assert "did not take" in str(failed.__cause__)
        assert as_it_stood(vehicle) == before and tokens(net, "Away") == [] and tokens(net, "Platform") == ["Bram"]

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("as_new", [False, True], ids=["passed on", "as a new token"])
    def test_a_net_moved_into_a_port_lands_with_the_firing(self, how, as_new):
        seen: list = []
        net = road(parking(as_new, seen), passed_on=not as_new)
        [bus_net], [the_garage], [garage_id] = tokens(net, "Road"), tokens(net, "Garages"), ids(net, "Garages")
        asyncio.run(fire(net, how))
        assert seen == [[]], "the transition function does not see its own put"
        assert tokens(net, "Road") == [] and tokens(the_garage, "Bays")[0] is bus_net
        assert ids(the_garage, "Bays") == [1], "an id of the garage's"
        assert tokens(net, "Garages")[0] is the_garage and ids(net, "Garages") == [garage_id]

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("park_it", [park, park_as_new], ids=["passed on", "as a new token"])
    @pytest.mark.parametrize("fail", [failing, landing_badly], ids=["raises", "lands badly"])
    def test_a_net_moved_into_a_port_stays_where_it_was_when_the_firing_fails(self, how, park_it, fail):
        net = road(fail(park_it), passed_on=park_it is park)
        fails(net, how)
        self.on_the_road_alone(net)

    def test_through_the_runner_too(self):
        net, lines = through_the_runner(road_and_garage_failing, "road-and-garage")
        [firing] = lines[-1]["result"]["firings"]
        assert firing["status"] == "failed"
        self.on_the_road_alone(net)

    def on_the_road_alone(self, net: Net) -> None:
        [bus_net], [the_garage] = tokens(net, "Road"), tokens(net, "Garages")
        assert tokens(the_garage, "Bays") == [], "the bus is on the road alone"
        assert isinstance(bus_net, Net) and bus_net.place("Seats").tokens == ["Ada"]


# --- what a transition function may do with a carried net ----------------------------------------------------


# What a transition function may not do with a carried net, each returning what the transition
# function awaits, if anything.
ACTS = {
    "a firing": lambda vehicle: fire_and_land(vehicle.cabin),
    "a step": lambda vehicle: fire_one(vehicle.cabin),
    "a sequential run": lambda vehicle: Runner.run(RunContext(net=vehicle.cabin)),
    "a concurrent run": lambda vehicle: Runner.run(RunContext(net=vehicle.cabin, mode=ExecutionMode("concurrent"))),
    "a runner's step": lambda vehicle: run_one(RunContext(net=vehicle.cabin)),
    "a turn": lambda vehicle: NestedNets.take_turn(vehicle.cabin, "ahead"),
    "a firing of a net inside": lambda vehicle: fire_and_land(vehicle.cabin.subnet("Engine")),
    "setting a parameter": lambda vehicle: NetParams.set(vehicle.cabin, "speed", 2),
    "loading a marking": lambda vehicle: NetJson.import_marking(vehicle.cabin, {"Seats": ["Zed"]}),
    "loading a saved form": lambda vehicle: NetJson.load_into(
        vehicle.cabin, saved_form(vehicle.cabin, {"Seats": ["Zed"]}),
    ),
}

WRITES_BY_A_READER = {
    "a put": lambda vehicle: NestedNets.put(vehicle.cabin, "Door", ["Bram"]),
    "a take": lambda vehicle: NestedNets.take(vehicle.cabin, "Seats"),
    "an Extend": lambda vehicle: Runner.drain_inbox(RunContext(
        net=vehicle.cabin, inbox=_queued(Extend("Door", ["Bram"])), strict=True)),
    "a SetTokens": lambda vehicle: Runner.drain_inbox(RunContext(
        net=vehicle.cabin, inbox=_queued(SetTokens("Seats", [])), strict=True)),
}


def _queued(command) -> asyncio.Queue:
    queue: asyncio.Queue = asyncio.Queue()
    queue.put_nowait(command)
    return queue


class TestWhatATransitionFunctionMayDoWithACarriedNet:

    def refused(self, act, does: str, exposed: bool = False) -> tuple[Exception, Vehicle, tuple]:
        """Fire a transition function that tries ``act`` on the net of the vehicle
        it took or read, catches the refusal and returns: the firing fails all the
        same, and the vehicle and its net are as they were."""
        caught = []

        async def function(vehicle: Vehicle) -> None:
            try:
                done = act(vehicle)
                if inspect.isawaitable(done):
                    await done
            except Exception as error:
                caught.append(error)

        vehicle = Vehicle(name="Bus", cabin=cabin("Ada", "Cato", door=("Eve",), exposed=exposed, engine=True))
        net = city(function, does=does, vehicle=vehicle, out=False)
        before = as_it_stood(vehicle)
        failed = fails(net)
        assert caught, "refused as the transition function runs"
        assert failed.__cause__ is caught[0], "the firing fails though the transition function caught it"
        assert tokens(net, "Depot")[0] is vehicle and as_it_stood(vehicle) == before
        assert tokens(vehicle.cabin.subnet("Engine"), "Door") == ["Finn"]
        return caught[0], vehicle, before

    @pytest.mark.parametrize("does", ["take", "read"])
    @pytest.mark.parametrize("act", ACTS)
    def test_a_transition_function_does_none_of_these_with_a_net_it_took_or_read(self, act, does):
        refusal, _, _ = self.refused(ACTS[act], does)
        assert isinstance(refusal, HeldByFiringError)
        if act in ("a firing", "a step", "a sequential run", "a concurrent run", "a runner's step", "a turn"):
            assert "fires on its own turn" in str(refusal) and refusal.holder == "caller"
        if act == "a firing of a net inside":
            assert refusal.holder == "inside"

    @pytest.mark.parametrize("exposed", [False, True], ids=["encapsulated", "exposed"])
    @pytest.mark.parametrize("write", WRITES_BY_A_READER)
    def test_a_transition_function_that_read_the_token_writes_nothing_in_its_net(self, write, exposed):
        refusal, _, _ = self.refused(WRITES_BY_A_READER[write], "read", exposed=exposed)
        assert isinstance(refusal, HeldByFiringError) and "only reads the net it carries" in str(refusal)

    def test_a_transition_function_that_read_the_token_writes_nothing_in_a_net_inside_it(self):
        refusal, _, _ = self.refused(
            lambda vehicle: NestedNets.put(vehicle.cabin.subnet("Engine"), "Door", ["Bram"]), "read", exposed=True,
        )
        assert isinstance(refusal, HeldByFiringError) and refusal.holder == "inside"

    def test_a_transition_function_that_took_the_token_writes_at_the_ports_its_arc_reaches_and_a_refusal_lands_nothing(self):
        def function(vehicle: Vehicle) -> PassOn[Vehicle]:
            NestedNets.put(vehicle.cabin, "Seats", ["Bram"])
            NestedNets.put(vehicle.cabin, "Door", ["Cato"])
            return PassOn(vehicle)

        net = city(function, reaches=("Seats",), passes_on="vehicle")
        [vehicle] = tokens(net, "Depot")
        failed = fails(net)
        assert isinstance(failed.__cause__, UndeclaredReachError) and failed.__cause__.place == "Door"
        assert tokens(vehicle.cabin, "Seats") == ["Ada"] and tokens(vehicle.cabin, "Door") == []


# --- a transition function writes only in the net its own token carries ------------------------------


def deep_cabin(exposed: bool) -> Net:
    """A cabin with a net inside it two ways, each with Finn at its door: the
    subnet of ``Engine`` and the net a locker in ``Lockers`` carries. ``exposed``
    declares all three nets exposed."""
    return NetOperations.build([
        Place("Door", str, port=True),
        Place("Seats", str, ["Ada"], port=True),
        SubnetPlace("Engine", cabin(door=("Finn",), exposed=exposed)),
        Place("Lockers", Net, [cabin(door=("Finn",), exposed=exposed)], nested=True, stepping="passive"),
    ], exposed=exposed)


INNER = {
    "a subnet place's net": lambda vehicle: vehicle.cabin.subnet("Engine"),
    "a net a token carries": lambda vehicle: tokens(vehicle.cabin, "Lockers")[0],
}

DEEP_WRITES = {
    "a put": lambda net, passenger: NestedNets.put(net, "Door", ["Bram"]),
    "a take": lambda net, passenger: NestedNets.take(net, "Door"),
    "an Extend": lambda net, passenger: Runner.drain_inbox(RunContext(
        net=net, inbox=_queued(Extend("Door", ["Bram"])), strict=True)),
    "a SetTokens": lambda net, passenger: Runner.drain_inbox(RunContext(
        net=net, inbox=_queued(SetTokens("Door", [])), strict=True)),
    "a PassOn moved in": lambda net, passenger: NestedNets.put(net, "Door", [PassOn(passenger)]),
}


class TestATransitionFunctionWritesOnlyInTheNetItsTokenCarries:
    """A transition function that took a token writes in the net that token
    carries and in no net inside it, at any depth, whether or not the nets on
    the way are exposed; what goes deeper is put at a place of the carried net
    and moved on by a transition of that net. The program still writes there
    between firings where every net on the way is exposed."""

    def writing(self, write, exposed: bool) -> tuple[Net, Vehicle, list]:
        """A city whose ``Depart`` takes the vehicle and a passenger, tries
        ``write`` with them, catches the refusal and passes the vehicle on."""
        caught: list = []

        def function(vehicle: Vehicle, passenger: str) -> PassOn[Vehicle]:
            try:
                write(vehicle, passenger)
            except Exception as error:
                caught.append(error)
            return PassOn(vehicle)

        vehicle = Vehicle(name="Bus", cabin=deep_cabin(exposed))
        return city(function, vehicle=vehicle, platform=("Bram",), passes_on="vehicle"), vehicle, caught

    def refused_deeper(self, net: Net, vehicle: Vehicle, caught: list, inner: Net, place: str) -> None:
        """The firing failed for the refusal the transition function caught,
        named for the inner net and its place, and every net is as it was."""
        before = as_it_stood(vehicle), list(inner.place("Door").tokens), list(inner.place("Door").token_ids)
        counter = inner.next_token_id
        failed = fails(net)
        [refusal] = caught
        assert failed.__cause__ is refusal, "the firing fails though the transition function caught the refusal"
        assert type(refusal) is EncapsulatedNetError and refusal.deeper and refusal.around is None
        assert (refusal.net, refusal.place) == (f"#{inner.net_id}", place)
        assert "a transition function writes only in the net its own token carries" in str(refusal)
        assert "let a transition of that net move it on" in str(refusal)
        assert tokens(net, "Depot")[0] is vehicle and tokens(net, "Platform") == ["Bram"] and tokens(net, "Away") == []
        assert (as_it_stood(vehicle), list(inner.place("Door").tokens), list(inner.place("Door").token_ids)) == before
        assert inner.next_token_id == counter

    @pytest.mark.parametrize("exposed", [False, True], ids=["encapsulated", "exposed all the way"])
    @pytest.mark.parametrize("where", INNER)
    @pytest.mark.parametrize("write", DEEP_WRITES)
    def test_a_write_into_a_net_inside_is_refused_and_the_firing_fails(self, write, where, exposed):
        net, vehicle, caught = self.writing(lambda v, p: DEEP_WRITES[write](INNER[where](v), p), exposed)
        self.refused_deeper(net, vehicle, caught, INNER[where](vehicle), "Door")

    @pytest.mark.parametrize("exposed", [False, True], ids=["encapsulated", "exposed all the way"])
    @pytest.mark.parametrize("write", ["a put", "a take"])
    def test_a_write_by_the_port_pair_is_refused_for_the_subnet(self, write, exposed):
        def by_the_pair(vehicle: Vehicle, passenger: str) -> None:
            if write == "a put":
                NestedNets.put(vehicle.cabin, Port("Engine", "Door"), ["Bram"])
            else:
                NestedNets.take(vehicle.cabin, Port("Engine", "Door"))

        net, vehicle, caught = self.writing(by_the_pair, exposed)
        self.refused_deeper(net, vehicle, caught, vehicle.cabin.subnet("Engine"), "Door")

    def test_the_program_writes_deeper_between_firings_where_a_transition_function_is_refused(self):
        """Every net exposed, the city included: the program's writes land in both
        nets inside the cabin, by the net and by the pair, and a transition
        function's write into one of them is still refused."""
        caught: list = []

        def function(vehicle: Vehicle, passenger: str) -> PassOn[Vehicle]:
            try:
                NestedNets.put(vehicle.cabin.subnet("Engine"), "Door", [PassOn(passenger)])
            except Exception as error:
                caught.append(error)
            return PassOn(vehicle)

        vehicle = Vehicle(name="Bus", cabin=deep_cabin(exposed=True))
        world = NetOperations.build([
            Place("Depot", Vehicle, [vehicle], nested=True, stepping="passive"),
            Place("Away", Vehicle, nested=True, stepping="passive"),
            Place("Platform", str, ["Bram"]),
            Transition("Depart", function, inputs=[Arcs.take("vehicle", "Depot", reaches=("Door",)),
                                               Arcs.take("passenger", "Platform")],
                       outputs=[Arcs.output("away", "Away", passes_on="vehicle")]),
        ], exposed=True)
        engine, locker = vehicle.cabin.subnet("Engine"), tokens(vehicle.cabin, "Lockers")[0]
        for inner in (engine, locker):
            NestedNets.put(inner, "Door", ["Gus"])
        NestedNets.put(vehicle.cabin, Port("Engine", "Door"), ["Hal"])
        assert tokens(engine, "Door") == ["Finn", "Gus", "Hal"] and tokens(locker, "Door") == ["Finn", "Gus"]
        self.refused_deeper(world, vehicle, caught, engine, "Door")
