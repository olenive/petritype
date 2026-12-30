"""The scrapyard, for the tests of when a net is held still
(``rules/nets-inside-nets.md`` 21).

Each car is a token that carries its own net of jobs, ``Remove radio`` and ``Drain
oil``. In the yard ``Crush`` consumes a car, and needs an operator, who comes back as it
lands. A car is busy while the function of ``Remove radio`` runs in its net; it waits at
the car's gate, which the test opens. ``Drain oil`` could start all the while: a busy car
that is not held still starts it at its next turn.

What else the yard can do is named as it is built (``Scrapyard.build``)."""

import asyncio
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

import pytest

from petritype import Arcs, Filters, Firable, FiringCounts, Net, NetOperations, PassOn, Place, Results, Transition
from petritype.core.firings import Firing
from petritype.core.net_components import NetHeldError


@dataclass
class Car:
    """A car, the gate the function of its ``Remove radio`` waits at, and what its net did."""

    net: Net
    gate: asyncio.Event
    story: list[str] = field(default_factory=list)


class Scrapyard:
    """Functions that build the yard and its cars, and say which car is held still."""

    @staticmethod
    def car(name: str, story: list[str], *, jobs: bool = True) -> Car:
        """A car; without ``jobs``, one whose jobs are done. Each function of its net
        adds what it does to ``story`` as it begins."""
        gate = asyncio.Event()

        async def remove_radio(radio: int) -> int:
            story.append(f"Remove radio, {name}")
            await asyncio.wait_for(gate.wait(), 5)
            return radio

        def drain_oil(oil: int) -> int:
            story.append(f"Drain oil, {name}")
            return oil

        return Car(NetOperations.build([
            Place("Radio", int, [1] if jobs else []), Place("Oil", int, [1] if jobs else []), Place("Parts", int),
            Transition("Remove radio", remove_radio,
                       inputs=[Arcs.take("radio", "Radio")], outputs=[Arcs.output("part", "Parts")]),
            Transition("Drain oil", drain_oil, inline=True,
                       inputs=[Arcs.take("oil", "Oil")], outputs=[Arcs.output("part", "Parts")]),
        ], params={"name": name}, exposed=True), gate, story)

    @staticmethod
    def build(
        cars: list[Car], *more: Any, operators: int = 1, crush: Optional[Callable] = None,
        declared: Optional[Mapping[str, Any]] = None, stepping: Any = "take_turns", **options: Any,
    ) -> Net:
        """The yard with ``cars``. ``Crush`` may fire as often at once as there are
        ``operators``; ``declared`` is what it declares besides, and ``crush`` another
        transition function. ``more`` are places and transitions declared after it."""
        story = cars[0].story

        def crushes(car: Net, operator: str) -> Results:
            story.append(f"Crush, {car.params['name']}")
            return Results(scrap=car.params["name"], operator=operator)

        return NetOperations.build([
            Place("Cars", Net, [car.net for car in cars], nested=True, stepping=stepping),
            Place("Operators", str, [f"operator {n + 1}" for n in range(operators)]),
            Place("Scrap", str),
            Transition("Crush", crush or crushes, outputs=[Arcs.output("scrap", "Scrap"), Arcs.output("operator", "Operators")], **{
                "inline": True, "auto_concurrency": operators,
                "inputs": [Arcs.take("car", "Cars"), Arcs.take("operator", "Operators")], **(declared or {}),
            }),
            *more,
        ], exposed=True, **options)

    @staticmethod
    async def busy(car: Car) -> Firing:
        """``Remove radio`` launched in ``car``, its function running until the gate opens."""
        firing = await NetOperations.fire(car.net, "Remove radio")
        assert firing is not None
        for _ in range(3):  # its task begins
            await asyncio.sleep(0)
        assert car.story.pop() == f"Remove radio, {car.net.params['name']}"
        return firing

    @staticmethod
    async def radio_removed(car: Car, firing: Firing) -> None:
        """The gate of ``car`` opened, and its ``Remove radio`` landed."""
        car.gate.set()
        await NetOperations.wait(car.net, [firing])
        assert firing.outcome is not None and firing.outcome.landed, firing.outcome

    @staticmethod
    def held(car: Car) -> Optional[str]:
        """The transition that holds ``car`` still, or ``None``."""
        found = Firable.holding_it(car.net)
        return None if found is None else found[0]

    @staticmethod
    async def assert_held(car: Car, by: str = "Crush") -> None:
        """``car`` is held still ``by`` the transition named: its ``Drain oil`` is
        refused, and nothing in it changed."""
        assert Scrapyard.held(car) == by
        before = FiringCounts.of_net(car.net)
        with pytest.raises(NetHeldError) as refused:
            await NetOperations.fire(car.net, "Drain oil")
        assert refused.value.transition == by
        assert FiringCounts.of_net(car.net) == before

    @staticmethod
    async def assert_not_held(car: Car) -> None:
        """``car`` is held still by nothing: its ``Drain oil`` starts, asked by name."""
        assert Scrapyard.held(car) is None
        firing = await NetOperations.fire(car.net, "Drain oil")
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert car.story.pop() == f"Drain oil, {car.net.params['name']}"


def lunch(story: list[str]) -> list[Any]:
    """``Lunch`` takes an operator, who does not come back."""
    def eats(operator: str) -> str:
        story.append("Lunch")
        return operator

    return [Place("Away", str), Transition(
        "Lunch", eats, inline=True, inputs=[Arcs.take("operator", "Operators")], outputs=[Arcs.output("away", "Away")],
    )]


def weigh(story: list[str], trucks: tuple = ("truck 1", "truck 2", "truck 3"), **options: Any) -> list[Any]:
    """``Weigh`` weighs one of ``trucks``, and needs nothing that ``Crush`` needs."""
    def weighs(truck: str) -> str:
        story.append(f"Weigh, {truck}")
        return truck

    options.setdefault("inputs", [Arcs.take("truck", "Trucks")])
    options.setdefault("inline", True)
    return [Place("Trucks", str, list(trucks)), Place("Weighed", str), Transition(
        "Weigh", weighs, outputs=[Arcs.output("weighed", "Weighed")], **options,
    )]


def tow(story: list[str], which: str) -> list[Any]:
    """``Tow`` moves the car named ``which`` to the road, whatever runs in it."""
    def tows(towed: Net) -> PassOn:
        story.append(f"Tow, {which}")
        return PassOn(towed)

    return [Place("Road", Net, nested=True, stepping="passive"), Transition(
        "Tow", tows, inline=True,
        inputs=[Arcs.take("towed", "Cars", filter=Filters.function(lambda car: car.params["name"] == which, name=f"is {which}"))],
        outputs=[Arcs.output("road", "Road", passes_on="towed")],
    )]
