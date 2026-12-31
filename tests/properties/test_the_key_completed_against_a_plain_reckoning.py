"""Completion (``rules/nets-inside-nets.md`` 25) after any story of a van and its depot: what the
library says of the van, and the key ``completed`` of the token that carries it, equal a plain
reckoning. The reckoning notes by itself what each firing took, and knows what each may still put.

A firing stays reserved, in flight or between tries until the story ends it. The van checks what it
keeps at every use (``NetOperations.check_kept_answers``) in half of the stories, so that a missed
change is found both ways."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime
from typing import Any, Optional

import pytest
from hypothesis import settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from petritype import (
    Arcs, Clock, CompletionCriterion, Filters, NestedNets, Net, NetOperations, PassOn, Place, Port, QuantitativePlace, Query, Results,
    SubnetPlace, Timings, Transition, TransitionStatuses,
)

pytestmark = pytest.mark.property

NINE = datetime.datetime(2026, 12, 31, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
HOLD = Port("Trailer", "Hold")
PLACES = ("Dock", "Shelf", HOLD)
WAYS = ("reserved", "in flight", "between tries")
# What one firing of each job puts at most, by place, in tokens or, in the tank, in litres. ``Load`` is
# the depot's, which takes the van and may put one parcel on its shelf.
MOST: dict[str, dict[Any, int]] = {
    "Stow": {HOLD: 1}, "Sort": {"Shelf": 2}, "Pump": {"Tank": 5}, "Load": {"Shelf": 1}, "Bring": {"Dock": 1},
    "Check": {"Dock": 0},
}
# The jobs that pass on what they take, which is no other parcel when it comes back.
PASSES_ON = ("Check",)
TAKES_LITRES = {"Pump": 3}
PUTS: dict[str, Any] = {
    "Stow": Results(hold="lost"), "Sort": Results(shelf=["kept"]), "Pump": Results(log=1), "Bring": Results(dock="kept"),
    "Check": lambda parcel: Results(dock=PassOn(parcel)),
}

parcels = st.sampled_from(("lost", "kept"))
criteria = st.lists(st.builds(
    lambda place, least, most, filtered: CompletionCriterion(
        place, at_least=None if least is None else least * (4 if place == "Tank" else 1),
        at_most=(1 if least is None else None) if most is None else (most + (least or 0)) * (4 if place == "Tank" else 1),
        filter=Filters.function(is_lost, name="is lost") if filtered and place != "Tank" else None,
    ),
    st.sampled_from((*PLACES, "Tank")), st.none() | st.integers(0, 3), st.none() | st.integers(0, 3), st.booleans(),
), min_size=1, max_size=3)


def is_lost(parcel: str) -> bool:
    return parcel == "lost"


@dataclasses.dataclass
class UnderWay:
    """A firing under way, and the parcels it took, by place."""

    job: str
    net: Net
    firing: Any
    took: dict[Any, list[str]]
    gate: asyncio.Event


class Story(RuleBasedStateMachine):
    @initialize(
        checks=st.booleans(), declared=criteria, ways=st.tuples(*[st.sampled_from(WAYS)] * len(MOST)),
        dock=st.lists(parcels, max_size=3), shelf=st.lists(parcels, max_size=3), litres=st.integers(0, 12),
    )
    def begin(
        self, checks: bool, declared: list[CompletionCriterion], ways: tuple[str, ...], dock: list[str], shelf: list[str], litres: int,
    ) -> None:
        self.loop = asyncio.new_event_loop()
        self.ways = dict(zip(MOST, ways))
        self.under_way: list[UnderWay] = []
        self.gates: dict[str, asyncio.Event] = {}
        self.failed: set[str] = set()
        trailer = NetOperations.build([Place("Hold", str, port=True)], exposed=True)
        self.van = NetOperations.build([
            Place("Dock", str, dock), Place("Shelf", str, shelf, capacity=9), Place("Orders", int, [1] * 9), Place("Log", int),
            SubnetPlace("Trailer", trailer), QuantitativePlace("Tank", "whole", litres),
            self.job("Stow", [Arcs.take("parcel", "Dock")], [Arcs.output("hold", HOLD)]),
            self.job("Sort", [Arcs.take("parcel", "Shelf")], [Arcs.output("shelf", "Shelf", at_least=0, at_most=2)]),
            self.job("Pump", [Arcs.take("parcel", "Orders"), Arcs.take("out", "Tank", amount=3)],
                     [Arcs.output("log", "Log"), Arcs.output("tank", "Tank", amount=5)]),
            self.job("Bring", [Arcs.take("parcel", "Orders")], [Arcs.output("dock", "Dock")]),
            self.job("Check", [Arcs.take("parcel", "Dock")], [Arcs.output("dock", "Dock", passes_on="parcel")]),
            *declared,
        ], exposed=True)
        self.depot = NetOperations.build([
            Place("Vans", Net, [self.van], nested=True, autonomous=False), Place("Parked", int),
            Transition("Park", lambda van: 1, inline=True, inputs=[Arcs.take("van", "Vans", filter=Filters.equal("completed", True))],
                       outputs=[Arcs.output("parked", "Parked")]),
            Transition("Load", lambda van: 1, inline=True, waits_for_launch=True, outputs=[Arcs.output("parked", "Parked")],
                       inputs=[Arcs.take("van", "Vans", reaches=[Arcs.reach("Shelf", at_least=0, at_most=1)])]),
        ], exposed=True, clock=Clock.simulated(NINE))
        NetOperations.check_kept_answers(self.depot, checks)

    def job(self, name: str, inputs: list[Any], outputs: list[Any]) -> Transition:
        """A transition whose firing stays under way until the story ends it."""
        way = self.ways[name]
        self.gates[name] = asyncio.Event()

        def gives(parcel: Any) -> Results:
            return PUTS[name](parcel) if name in PASSES_ON else PUTS[name]

        def at_once(parcel: Any) -> Results:
            if way == "between tries" and name not in self.failed:
                self.failed.add(name)
                raise ValueError("nobody is at home")
            return gives(parcel)

        async def in_flight(parcel: Any) -> Results:
            await self.gates[name].wait()
            return gives(parcel)

        if way == "in flight":
            return Transition(name, in_flight, inputs=inputs, outputs=outputs)
        declared: dict[str, Any] = {"waits_for_launch": True} if way == "reserved" else {
            "tries": 2, "wait_between_tries": Timings.after(MINUTE),
        }
        return Transition(name, at_once, inline=True, inputs=inputs, outputs=outputs, **declared)

    def contents(self) -> dict[Any, list[str]]:
        return {place: list(self.van.place(place).tokens) for place in PLACES}

    def held(self) -> bool:
        return any(each.job == "Load" for each in self.under_way)

    @rule(name=st.sampled_from(tuple(MOST)))
    def fire(self, name: str) -> None:
        net = self.depot if name == "Load" else self.van
        if any(each.job == name for each in self.under_way) or (net is self.van and self.held()):
            return
        if name == "Load" and self.under_way or not TransitionStatuses.of(net, name).enabling.enabled:
            return
        self.failed.discard(name)
        if name in self.gates:
            self.gates[name].clear()
        before = self.contents()
        firing = self.loop.run_until_complete(NetOperations.fire(net, name))
        assert firing is not None and firing.outcome is None
        took = {place: list(tokens) for place, tokens in before.items()}
        for place, left in self.contents().items():
            for token in left:
                took[place].remove(token)
        self.under_way.append(UnderWay(name, net, firing, took, self.gates.get(name, asyncio.Event())))

    @rule(which=st.integers(0, 5), lands=st.booleans())
    def end(self, which: int, lands: bool) -> None:
        if not self.under_way:
            return
        flight = self.under_way[which % len(self.under_way)]
        way = "reserved" if flight.job == "Load" else self.ways[flight.job]
        if flight.job != "Load" and self.held():
            return
        if way == "in flight":
            flight.gate.set()
            self.loop.run_until_complete(NetOperations.wait(flight.net, [flight.firing]))
        elif flight.job == "Load" or not lands:
            self.loop.run_until_complete(NetOperations.cancel(flight.net, firing=flight.firing.id))
        elif way == "reserved":
            self.loop.run_until_complete(NetOperations.launch(flight.net, firing=flight.firing.id))
        else:
            return  # its second try is due on the clock, which every other firing goes by too
        self.under_way.remove(flight)

    @rule()
    def a_minute_passes(self) -> None:
        """Each firing that is between tries has its second try, and lands."""
        waiting = [each for each in self.under_way if each.net is self.van and self.ways[each.job] == "between tries"]
        if not waiting or self.held():
            return
        NetOperations.advance(self.depot, by=MINUTE)
        self.loop.run_until_complete(NetOperations.wait(self.van, [each.firing for each in waiting]))
        assert all(each.firing.outcome is not None and each.firing.outcome.landed for each in waiting)
        self.under_way = [each for each in self.under_way if each not in waiting]

    @rule(place=st.sampled_from(PLACES), parcel=parcels, puts=st.booleans())
    def write(self, place: Any, parcel: str, puts: bool) -> None:
        if self.held() or (place == HOLD and any(each.job == "Stow" for each in self.under_way)):
            return
        if puts and (place != "Shelf" or len(self.van.place("Shelf").tokens) < 4):
            NestedNets.put(self.van, place, [parcel])
        elif not puts and self.van.place(place).tokens:
            NestedNets.take(self.van, place)

    def plainly_met(self, criterion: CompletionCriterion) -> bool:
        """Whether ``criterion`` is met, by the three counts, one after another. What a firing took makes
        up for what it may put only as far as the filter accepts it."""
        place = criterion.place

        def counts(tokens: Any) -> int:
            return sum(criterion.filter is None or is_lost(token) for token in tokens)

        def took(each: UnderWay) -> int:
            return TAKES_LITRES.get(each.job, 0) if place == "Tank" else counts(each.took.get(place, ()))

        coming = sum(max(MOST[each.job].get(place, 0) - took(each), 0) for each in self.under_way)
        out = sum(took(each) for each in self.under_way)
        present = int(NestedNets.level(self.van, "Tank").amount) if place == "Tank" else counts(self.van.place(place).tokens)
        enough = criterion.at_least is None or present >= criterion.at_least
        return enough and (criterion.at_most is None or present + out + coming <= criterion.at_most)

    @invariant()
    def completion_is_what_a_plain_reckoning_finds(self) -> None:
        van: Optional[Net] = getattr(self, "van", None)
        if van is None:
            return
        expected = all([self.plainly_met(criterion) for criterion in van.completion_criteria])
        assert NetOperations.completed(van) is expected
        if not self.held():
            found = Query.matches(self.depot, Filters.equal("completed", True), places=["Vans"])
            assert len(found) == expected
            assert TransitionStatuses.of(self.depot, "Park").enabling.enabled is expected

    def teardown(self) -> None:
        if not hasattr(self, "loop"):
            return
        for gate in self.gates.values():
            gate.set()
        in_flight = [each.firing for each in self.under_way if self.ways.get(each.job) == "in flight"]
        if in_flight and not self.held():
            self.loop.run_until_complete(NetOperations.wait(self.van, in_flight))
        self.loop.close()


TestStory = Story.TestCase
TestStory.settings = settings(stateful_step_count=20)
