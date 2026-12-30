"""Transit: vehicles whose cabins are Petri nets of their own (nets as tokens).

The conformance net ``transit`` of PROTOCOL.md §11. An outer net, the city,
holds vehicle tokens standing at the stops of a loop (Depot, Central, Harbour,
Airport, and round again) or in transit; each vehicle holds an inner net, its
cabin, whose structure depends on the kind of vehicle (a bus seats and stands
its passengers, a ferry has two decks, a shuttle only seats). The outer net
never shares a place with a cabin: it reaches inside only through the vehicle
tokens its firings hold, and only at the cabin's ports, the places a cabin marks
``port=True``: putting passengers in at the door and taking them out, opening
the doors, and posting an announcement.
Each arc of the city that takes a vehicle names the ports its transition function
reaches (``reaches``), and the function is held to them, so the drawing of the city shows
every way it reaches into a cabin, and what it puts and removes there: ``Board``
moves the passenger it takes in at the door (``passes on``), and ``Alight`` removes
the one passenger at the door and ``Arrive`` every closed door, putting none there.
``Board`` and ``Alight`` pass the vehicle on back to its stop, where it keeps its
id and its position. Passengers are plain strings, passed on (``PassOn``) as they
move about a cabin. A vehicle whose destination changes,
as it departs and as it arrives, is a new token that carries its cabin on. The city
is encapsulated too, as every net not declared exposed is: its one port is ``Depot``,
where a vehicle comes into service from outside (an ``inject`` of a saved
vehicle, PROTOCOL.md §12.5).

The net runs its journey on its own. The vehicle's state is where its doors
are: its cabin holds one token per door, the door's name, in one of two
places, ``Doors Open`` and ``Doors Closed`` (a bus has one door, ``Front``; a
ferry two, ``Bow`` and ``Stern``). A door open with no announcement standing
is boarding, a door open with an announcement standing is alighting, every door
closed is under way. A cabin's own transitions say so with arcs: a read arc on
``Doors Open`` and an inhibitor arc on ``Announcements`` for boarding, a read arc
on ``Announcements`` for alighting. The city's guards are handed the vehicle and
read its cabin (board while boarding, alight while alighting, depart once every
door is closed), the cabin closes the doors (``Close Doors``, one door a firing,
once everyone at the door has settled) and ``Arrive`` opens them in its own
function as it puts up the announcement. So a fire that leaves the choice to the
city carries every passenger to ``Arrived``, again and again, with nothing
switched off and no transition picked by name. A passenger who alights goes to
``Arrived``, never back onto a platform, where they would board again.

The city and its cabins launch in turn, so a cabin left to itself would close its
doors before everyone had boarded. The city tells it when to: ``Close Doors``
takes a token from the cabin's port ``Departure Signal``, one for each door, and only
the city's ``Signal <stop>`` puts them there. Those transitions have the lowest
priority in the city, so that they fire only once it has nothing else to fire:
nobody else can board, alight, depart or arrive.

Run it to watch the journey, with the city's event log showing the inner firings
under the path of the vehicle they happened in::

    uv run python examples/tokens_as_nets/transit.py
"""

from __future__ import annotations

import asyncio
from enum import StrEnum
from typing import Literal, Optional, Union

from pydantic import BaseModel

from petritype import Guards, PassOn, Placement, Results, petri_net
from petritype.core.events import InnerFiring, Landed, Nested, PathStep
from petritype.core.net_components import (
    Arcs,
    InputArc,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.nested import NestedNets
from petritype.core.serialisation import Templates


class Location(StrEnum):
    """The stops, in the order of the loop every vehicle follows."""

    DEPOT = "Depot"
    CENTRAL = "Central"
    HARBOUR = "Harbour"
    AIRPORT = "Airport"


LOCATIONS = tuple(stop.value for stop in Location)
NEXT_STOP = {stop: Location(LOCATIONS[(index + 1) % len(LOCATIONS)]) for index, stop in enumerate(LOCATIONS)}
Kind = Literal["Bus", "Tram", "Ferry", "Shuttle"]

# The doors of each template, by name, in the order they are seeded and closed.
DOORS = {"Cabin": ("Front",), "Deck": ("Bow", "Stern"), "Pod": ("Front",)}
# What is in a cabin but is not a passenger.
NOT_PASSENGERS = ("Announcements", "Doors Open", "Doors Closed", "Departure Signal")


class Vehicle(BaseModel):
    """A vehicle token: its cabin is an inner net, named ``cabin`` whatever the kind.
    Its JSON form is its fields with the cabin in its saved form (template,
    marking, params, switched_on, stepping), so a vehicle can be saved, injected and restored.
    ``destination`` is set only while the vehicle is in transit."""

    name: str
    kind: Kind
    destination: Optional[Location] = None
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


# --- the inner nets: one template per kind -------------------------------------------------


def passenger_moves(passenger: str) -> PassOn[str]:
    """A passenger moves on, passed on."""
    return PassOn(passenger)


def boards(passenger: str, doors_open: str) -> PassOn[str]:
    """A passenger moves in from the door, while a door is open (``doors_open``, read) and
    no announcement stands."""
    return PassOn(passenger)


def finds_a_place(passenger: str, seated: list[str], doors_open: str) -> PassOn[str]:
    """A passenger at the door sits or stands, as the guard on ``seated`` allows."""
    return PassOn(passenger)


def makes_for_the_door(passenger: str, announcements: str) -> PassOn[str]:
    """A passenger makes for the door while an announcement stands (``announcements``, read)."""
    return PassOn(passenger)


def door_closes(open_door: str, signal: str) -> PassOn[str]:
    """One door closes: its name passes from ``Doors Open`` to ``Doors Closed``, passed on,
    and the signal to close it is done with."""
    return PassOn(open_door)


def discard(announcement: str) -> None:
    """Everyone has left: the announcement is done with."""
    return None


def _count(net: Net, place: str) -> int:
    return len(net.place(place).tokens)


def boarding(cabin: Net) -> bool:
    """A door is open and no announcement stands: passengers may come aboard."""
    return _count(cabin, "Doors Open") > 0 and _count(cabin, "Announcements") == 0


def alighting(cabin: Net) -> bool:
    """An announcement stands: passengers make for the door. It stands only while the
    doors are open (``Arrive`` opens them as it puts it up, and ``Close Doors``
    waits until it is cleared)."""
    return _count(cabin, "Announcements") > 0


def under_way(cabin: Net) -> bool:
    """Every door is closed."""
    return _count(cabin, "Doors Open") == 0


def _doors_places(doors: tuple[str, ...]) -> list:
    """The four places every template has besides where passengers go:
    announcements, the two places of the doors, every door seeded open, and the
    signal to close them. All four are ports: ``Arrive``, a transition of the city,
    opens the doors and puts up the announcement, and ``Signal <stop>`` gives the signal."""
    return [
        Place("Announcements", str, port=True),
        Place("Doors Open", str, list(doors), port=True),
        Place("Doors Closed", str, port=True),
        Place("Departure Signal", str, port=True),
    ]


def _empty(place: str) -> InputArc:
    """An inhibitor arc that holds its transition back while ``place`` holds anyone,
    named after the place; on ``Seats`` it is ``seated``, since ``seats`` names a
    parameter."""
    return Arcs.inhibit("seated" if place == "Seats" else place.lower().replace(" ", "_"), place)


def _doors_transitions(passenger_places: tuple[str, ...]) -> list:
    """The two transitions common to every template: ``Close Doors`` moves one door
    from ``Doors Open`` to ``Doors Closed`` once the city has signalled, nobody is left at
    the door and no announcement stands (nobody need be aboard: an empty vehicle closes up
    and moves on), so a vehicle with two doors fires it twice; ``Clear Announcement``
    consumes the announcement once nobody is aboard at all."""
    return [
        Transition(
            "Close Doors", door_closes,
            inputs=[
                Arcs.take("open_door", "Doors Open"), Arcs.take("signal", "Departure Signal"),
                _empty("Door"), _empty("Announcements"),
            ],
            outputs=[Arcs.output("doors_closed", "Doors Closed", passes_on="open_door")],
        ),
        Transition(
            "Clear Announcement", discard,
            inputs=[Arcs.take("announcement", "Announcements"), *(_empty(place) for place in passenger_places)],
        ),
    ]


def _boarding() -> list[InputArc]:
    """A door is open and no announcement stands: a read arc and an inhibitor arc."""
    return [Arcs.read("doors_open", "Doors Open"), _empty("Announcements")]


def _alighting() -> InputArc:
    """An announcement stands: a read arc."""
    return Arcs.read("announcements", "Announcements")


def seat_free(seated: list[str], seats: int) -> bool:
    """``Sit``'s guard: fewer are seated than the cabin has seats."""
    return len(seated) < seats


def seats_full(seated: list[str], seats: int) -> bool:
    """``Stand``'s guard: every seat is taken."""
    return len(seated) >= seats


def _finding_a_place() -> list[InputArc]:
    """The arcs of ``Sit`` and ``Stand``: a passenger from the door, everyone seated, for
    the guard to count, and boarding."""
    return [Arcs.take("passenger", "Door"), Arcs.read("seated", "Seats", list_of="all"), *_boarding()]


@Templates.template("Cabin")
def build_cabin(seats: int = 2, capacity: int = 6) -> Net:
    """``Cabin`` (Bus, Tram), one door, ``Front``: while boarding, passengers at the
    door sit while there are seats, else stand; once alighting they go to the door
    from wherever they are."""

    return NetOperations.build([
        Place("Door", str, port=True),
        Place("Seats", str),
        Place("Standing", str),
        *_doors_places(DOORS["Cabin"]),
        Transition(
            "Sit", finds_a_place, guard=Guards.function(seat_free),
            inputs=_finding_a_place(),
            outputs=[Arcs.output("seats", "Seats", passes_on="passenger")],
        ),
        Transition(
            "Stand", finds_a_place, guard=Guards.function(seats_full),
            inputs=_finding_a_place(),
            outputs=[Arcs.output("standing", "Standing", passes_on="passenger")],
        ),
        Transition(
            "Go To Door", makes_for_the_door,
            inputs=[Arcs.take("passenger", "Seats"), _alighting()],
            outputs=[Arcs.output("door", "Door", passes_on="passenger")],
        ),
        Transition(
            "Go To Door From Standing", makes_for_the_door,
            inputs=[Arcs.take("passenger", "Standing"), _alighting()],
            outputs=[Arcs.output("door", "Door", passes_on="passenger")],
        ),
        *_doors_transitions(("Door", "Seats", "Standing")),
    ], params={"seats": seats, "capacity": capacity}, template="Cabin")


@Templates.template("Deck")
def build_deck(capacity: int = 40) -> Net:
    """``Deck`` (Ferry), two doors, ``Bow`` and ``Stern``: while boarding, passengers
    go below from the door; they may go up at any time; once alighting they come
    back to the door from either deck."""

    return NetOperations.build([
        Place("Door", str, port=True),
        Place("Lower Deck", str),
        Place("Upper Deck", str),
        *_doors_places(DOORS["Deck"]),
        Transition(
            "Go Below", boards,
            inputs=[Arcs.take("passenger", "Door"), *_boarding()],
            outputs=[Arcs.output("lower_deck", "Lower Deck", passes_on="passenger")],
        ),
        Transition(
            "Go Up", passenger_moves,
            inputs=[Arcs.take("passenger", "Lower Deck")],
            outputs=[Arcs.output("upper_deck", "Upper Deck", passes_on="passenger")],
        ),
        Transition(
            "Go To Door", makes_for_the_door,
            inputs=[Arcs.take("passenger", "Lower Deck"), _alighting()],
            outputs=[Arcs.output("door", "Door", passes_on="passenger")],
        ),
        Transition(
            "Go To Door From Upper Deck", makes_for_the_door,
            inputs=[Arcs.take("passenger", "Upper Deck"), _alighting()],
            outputs=[Arcs.output("door", "Door", passes_on="passenger")],
        ),
        *_doors_transitions(("Door", "Lower Deck", "Upper Deck")),
    ], params={"capacity": capacity}, template="Deck")


@Templates.template("Pod")
def build_pod(seats: int = 4) -> Net:
    """``Pod`` (Shuttle), one door, ``Front``: seats only, no standing, so it carries
    no more than it seats."""

    return NetOperations.build([
        Place("Door", str, port=True),
        Place("Seats", str),
        *_doors_places(DOORS["Pod"]),
        Transition(
            "Sit", finds_a_place, guard=Guards.function(seat_free),
            inputs=_finding_a_place(),
            outputs=[Arcs.output("seats", "Seats", passes_on="passenger")],
        ),
        Transition(
            "Go To Door", makes_for_the_door,
            inputs=[Arcs.take("passenger", "Seats"), _alighting()],
            outputs=[Arcs.output("door", "Door", passes_on="passenger")],
        ),
        *_doors_transitions(("Door", "Seats")),
    ], params={"seats": seats, "capacity": seats}, template="Pod")


# Registered by the decorators above: what rebuilds a cabin from a saved vehicle.
TEMPLATES = {name: Templates.get(name) for name in ("Cabin", "Deck", "Pod")}


# --- the outer net: functions reach inside the vehicle their firing holds ------------------


def aboard(vehicle: Vehicle) -> int:
    """How many passengers the vehicle carries, wherever they are in its cabin."""
    return sum(len(place.tokens) for place in vehicle.cabin.places if place.name not in NOT_PASSENGERS)


def board(passenger: str, vehicle: Vehicle) -> PassOn[Vehicle]:
    """One passenger steps in at the door, moved into the cabin as the token taken,
    and the vehicle is passed on where it stands."""
    NestedNets.put(vehicle.cabin, "Door", [PassOn(passenger)])
    return PassOn(vehicle)


def alight(vehicle: Vehicle) -> Results:
    """The passenger nearest the door steps out, and has arrived; the vehicle is
    passed on where it stands."""
    return Results(arrived=NestedNets.take(vehicle.cabin, "Door")[0], vehicle=PassOn(vehicle))


def departure_from(stop: str):
    """The transition function of ``Depart <stop>``. ``destination`` is the net parameter of that
    name, handed to the function because it declares a parameter so named and nothing
    else supplies it: when it names a place every departure goes there, and when it
    is ``None`` the vehicle goes on to the next stop of the loop. The vehicle that
    departs is a new token, the one taken with its destination set, which carries
    the cabin on. It leaves the cabin as it is: every door is closed already, which
    is what lets it depart."""

    def depart(vehicle: Vehicle, destination: Optional[Location]) -> Vehicle:
        return vehicle.model_copy(update={"destination": destination if destination is not None else NEXT_STOP[stop]})
    depart.__name__ = f"depart_{stop.lower()}"
    return depart


def signal_departure(vehicle: Vehicle) -> PassOn[Vehicle]:
    """The city tells the vehicle to close its doors, one signal for each that is open,
    and passes it on where it stands."""
    NestedNets.put(vehicle.cabin, "Departure Signal", ["Close"] * _count(vehicle.cabin, "Doors Open"))
    return PassOn(vehicle)


def arrive(vehicle: Vehicle) -> Vehicle:
    """The vehicle stops, opens its doors (every door, in order, from ``Doors
    Closed`` to ``Doors Open``) and announces where it is, which sets its
    passengers alighting. The doors open here, in the outer net's transition
    function, and not in an inner transition: they are all closed until then, so
    ``Depart`` could fire again before the cabin had its turn. What the function
    writes into the cabin lands as the firing lands."""
    cabin = vehicle.cabin
    NestedNets.put(cabin, "Doors Open", NestedNets.take(cabin, "Doors Closed", _count(cabin, "Doors Closed")))
    NestedNets.put(cabin, "Announcements", [f"Arrived at {vehicle.destination}"])
    return vehicle


def route_arrival(vehicle: Vehicle) -> Placement:
    """The placement function of ``Arrive``: along the output arc to the place the
    destination names, a new token that has forgotten it and carries the cabin on."""
    return Placement([(vehicle.destination.lower(), vehicle.model_copy(update={"destination": None}))])


# The city's guards: each is handed the vehicle its arc would hand the transition function, and
# reads its cabin.


def can_board(vehicle: Vehicle) -> bool:
    """The vehicle is boarding and has room."""
    return boarding(vehicle.cabin) and aboard(vehicle) < vehicle.cabin.params["capacity"]


def can_alight(vehicle: Vehicle) -> bool:
    """The vehicle is alighting and someone is at its door."""
    return alighting(vehicle.cabin) and _count(vehicle.cabin, "Door") > 0


def can_depart(vehicle: Vehicle) -> bool:
    """Every door of the vehicle is closed."""
    return under_way(vehicle.cabin)


def can_be_signalled(vehicle: Vehicle) -> bool:
    """The vehicle is boarding and has had no signal to close its doors."""
    return boarding(vehicle.cabin) and _count(vehicle.cabin, "Departure Signal") == 0


def city_nodes_and_arcs(vehicles: dict[str, list[Vehicle]], waiting: dict[str, list[str]]) -> list:
    """Every node and arc of the city, with the given seed: the vehicles standing
    at each stop and the passengers waiting on each platform. ``Depot`` is the
    city's port, where a new vehicle comes into service. The transitions that signal
    a departure have the lowest priority: the city signals once it has nothing else to
    fire."""
    nodes = [
        Place(stop, Vehicle, vehicles.get(stop, []), nested=True, stepping="take_turns", port=stop == "Depot")
        for stop in LOCATIONS
    ]
    nodes += [Place(f"Platform@{stop}", str, waiting.get(stop, [])) for stop in LOCATIONS]
    nodes += [
        Place("In Transit", Vehicle, nested=True, stepping="take_turns"),
        Place("Arrived", str),
    ]
    for stop in LOCATIONS:
        nodes += [
            Transition(
                f"Board {stop}", board, guard=Guards.function(can_board),
                inputs=[
                    Arcs.take("passenger", f"Platform@{stop}"),
                    Arcs.take("vehicle", stop, reaches=(Arcs.reach("Door", passes_on="passenger"),)),
                ],
                outputs=[Arcs.output("vehicle", stop, passes_on="vehicle")],
            ),
        ]
    for stop in LOCATIONS:
        nodes += [
            Transition(
                f"Alight {stop}", alight, guard=Guards.function(can_alight),
                inputs=[Arcs.take("vehicle", stop, reaches=(Arcs.reach("Door", removes=1),))],
                outputs=[Arcs.output("arrived", "Arrived"), Arcs.output("vehicle", stop, passes_on="vehicle")],
            ),
        ]
    for stop in LOCATIONS:
        nodes += [
            Transition(
                f"Depart {stop}", departure_from(stop), guard=Guards.function(can_depart),
                inputs=[Arcs.take("vehicle", stop)],
                outputs=[Arcs.output("in_transit", "In Transit")],
            ),
        ]
    nodes += [
        Transition(
            "Arrive", arrive, placement_function=route_arrival,
            inputs=[Arcs.take(
                "vehicle", "In Transit",
                reaches=(Arcs.reach("Doors Closed", removes_at_most="any"), "Doors Open", "Announcements"),
            )],
            outputs=[Arcs.output(stop.lower(), stop, at_least=0, at_most=1) for stop in LOCATIONS],
        ),
    ]
    for stop in LOCATIONS:
        nodes += [
            Transition(
                f"Signal {stop}", signal_departure, guard=Guards.function(can_be_signalled), priority=-1,
                inputs=[Arcs.take("vehicle", stop, reaches=("Departure Signal",))],
                outputs=[Arcs.output("vehicle", stop, passes_on="vehicle")],
            ),
        ]
    return nodes


# The seed's passengers, by the platform they wait on.
WAITING = {"Depot": ["Ada", "Bram", "Cato"], "Central": ["Dara", "Eve"], "Harbour": ["Finn", "Gwen"]}
PASSENGERS = tuple(passenger for queue in WAITING.values() for passenger in queue)


def build_city(record_events: bool = True, destination: Optional[Location] = None) -> Net:
    """The seed: a bus with two seats at the depot and a ferry at the harbour, both
    boarding and empty; seven passengers waiting on three platforms; no
    destination override unless one is given, so every vehicle follows the loop."""
    return NetOperations.build(
        city_nodes_and_arcs(
            vehicles={
                "Depot": [Vehicle(name="Bus 1", kind="Bus", cabin=build_cabin(seats=2))],
                "Harbour": [Vehicle(name="Ferry 1", kind="Ferry", cabin=build_deck())],
            },
            waiting={stop: list(queue) for stop, queue in WAITING.items()},
        ),
        params={"destination": destination},
        record_events=record_events,
    )


@petri_net(name="transit", description="Vehicles board, carry and alight passengers")
def transit(destination: Location | None = None) -> Net:
    """The city as the runner loads it. ``destination`` is the net parameter of
    that name, the override of the loop, and its annotation is its declared type:
    the runner decodes ``set_param`` by it (PROTOCOL.md §6.4), so the override
    takes one of the four stops or ``null``, in either order, and refuses anything else."""
    return build_city(destination=destination)


# --- stepping ---------------------------------------------------------------------------------


async def step(city: Net) -> Optional[Union[str, InnerFiring]]:
    """One firing, outer or inner, the engine's own choice: the city and its cabins
    launch in turn, the city first and then each cabin, in place order then token order,
    and one with nothing to fire is passed over. The city's choice is its first firable
    transition in declared order. Returns what fired: the city's transition by name, a cabin's as an
    ``InnerFiring`` (``InnerFiring((PathStep("Depot", 1, "cabin"),), "Sit")``),
    or ``None`` if nothing could."""
    firing = await NetOperations.fire(city, wait=True)
    if firing is None:
        return None
    if firing.outcome is not None and firing.outcome.error is not None:
        raise firing.outcome.error
    return InnerFiring(firing.path, firing.transition) if firing.path else firing.transition


def where(path: tuple[PathStep, ...]) -> str:
    """Where an inner net is, in words, for display: ``"the cabin of token 1 in
    Depot"``, one clause per level."""
    return ", in ".join(f"the {step.net or 'net'} of token {step.token} in {step.place}" for step in reversed(path))


def label(fired: Union[str, InnerFiring]) -> str:
    """What a step fired, in words, for display: the city's transition by name, a
    cabin's as ``"Sit, in the cabin of token 1 in Depot"``."""
    if isinstance(fired, InnerFiring):
        return f"{fired.transition}, in {where(fired.path)}"
    return fired


def travelling(city: Net) -> int:
    """How many passengers have not arrived: waiting on a platform or aboard a vehicle."""
    waiting = sum(_count(city, f"Platform@{stop}") for stop in LOCATIONS)
    vehicles = [vehicle for place in (*LOCATIONS, "In Transit") for vehicle in city.place(place).tokens]
    return waiting + sum(aboard(vehicle) for vehicle in vehicles)


def everyone_arrived(city: Net) -> bool:
    return travelling(city) == 0


async def journey(city: Net, budget: int = 200) -> list:
    """Step until every passenger is in ``Arrived``, or ``budget`` firings have been
    made, or nothing can fire; returns the city's event log. The vehicles never
    stop going round, so the passengers, not the net, say when the journey is over."""
    for _ in range(budget):
        if everyone_arrived(city) or await step(city) is None:
            break
    return city.drain_events()


def describe_log(events: list) -> list[str]:
    lines = []
    for event in events:
        if isinstance(event, Nested) and isinstance(event.event, Landed):
            lines.append(f"{event.event.transition}, in {where(event.path)}")
        elif isinstance(event, Landed):
            lines.append(event.transition)
    return lines


def main() -> None:
    city = build_city()
    events = asyncio.run(journey(city))
    for number, line in enumerate(describe_log(events), 1):
        print(f"{number:3}. {line}")
    print("arrived:", ", ".join(city.place("Arrived").tokens))


if __name__ == "__main__":
    main()
