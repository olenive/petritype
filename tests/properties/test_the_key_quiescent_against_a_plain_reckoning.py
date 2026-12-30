"""The key ``quiescent`` (``rules/nets-inside-nets.md`` 24) after any story of a scrapyard, its cars
and a trailer in each: it equals what a plain walk over the nets finds, which keeps nothing and
asks the library nothing but what is under way.

The yard checks what it keeps at every use (``NetOperations.check_kept_answers``) in half of the
stories, so that a missed change is found both ways."""

from __future__ import annotations

import asyncio
import datetime
from typing import Any, Optional

import pytest
from hypothesis import settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from petritype import (
    Arcs, Clock, Filters, Guards, Net, NetOperations, NestedNets, Place, PassOn, Query, Timings, Transition, TransitionStatuses,
)
from petritype.core.net_components import NetParams

pytestmark = pytest.mark.property

NINE = datetime.datetime(2026, 12, 30, 9, 0, tzinfo=datetime.timezone.utc)
RULES = ("inner_first", "take_turns", "outer_first", "passive")
QUIESCENT = Filters.equal("quiescent", True)
JOBS = ("Drain", "Book", "Mend")


def moved(oil: int) -> int:
    return oil


def broken(oil: int) -> int:
    raise ValueError("the tool is broken")


def is_open(oil: int, open: bool) -> bool:
    return open


def works(*more: Any) -> Net:
    """A net with three jobs: one that is done as it is fired, one whose firing is reserved, and one that
    fails once and waits for its second try. Each needs its net ``open`` and a token of its own."""
    def job(name: str, function: Any, **declared: Any) -> list[Any]:
        return [Place(f"For {name}", int), Transition(
            name, function, inline=True, guard=Guards.function(is_open),
            inputs=[Arcs.take("oil", f"For {name}")], outputs=[Arcs.output("done", "Done")], **declared,
        )]

    return NetOperations.build([
        Place("Done", int), *job("Drain", moved), *job("Book", moved, waits_for_launch=True),
        *job("Mend", broken, tries=2, wait_between_tries=Timings.after(datetime.timedelta(minutes=1))),
        *more,
    ], params={"open": True}, exposed=True)


def plainly_under_way(net: Net) -> bool:
    """Whether a firing is under way in ``net`` or a net inside it."""
    return bool(
        NetOperations.firings_reserved(net) or NetOperations.firings_in_flight(net) or NetOperations.firings_between_tries(net)
    ) or any(plainly_under_way(token) for place in net.places if place.nested for token in place.tokens)


def plainly_enabled(net: Net) -> bool:
    """Whether a job is enabled in ``net`` or a net inside it that rests in no passive place."""
    under_way = {
        firing.transition for firing in (*NetOperations.firings_reserved(net), *NetOperations.firings_between_tries(net))
    }
    own = net.params["open"] and any(
        net.place(f"For {name}").tokens and name not in net.switched_off and name not in under_way for name in JOBS
    )
    return bool(own) or any(
        plainly_enabled(token) for place in net.places if place.nested and place.stepping != "passive" for token in place.tokens
    )


class Story(RuleBasedStateMachine):
    @initialize(checks=st.booleans(), cars=st.integers(1, 2))
    def begin(self, checks: bool, cars: int) -> None:
        self.nets: list[Net] = []
        for _ in range(cars):
            trailer = works()
            self.nets += [works(Place("Hitch", Net, [trailer], nested=True, stepping="take_turns")), trailer]
        self.yard = NetOperations.build([
            Place("Cars", Net, self.nets[::2], nested=True, stepping="take_turns"),
            Place("Road", Net, nested=True, stepping="passive"),
            Transition("Leave", lambda car: PassOn(car), inline=True, inputs=[Arcs.take("car", "Cars", filter=QUIESCENT)],
                       outputs=[Arcs.output("road", "Road", passes_on="car")]),
            Transition("Return", lambda car: PassOn(car), inline=True,
                       inputs=[Arcs.take("car", "Road", filter=Filters.not_equal("quiescent", True))],
                       outputs=[Arcs.output("cars", "Cars", passes_on="car")]),
        ], exposed=True, clock=Clock.simulated(NINE))
        NetOperations.check_kept_answers(self.yard, checks)

    def chosen(self, which: int) -> Net:
        return self.nets[which % len(self.nets)]

    @rule(which=st.integers(0, 3), job=st.sampled_from(JOBS))
    def put(self, which: int, job: str) -> None:
        NestedNets.put(self.chosen(which), f"For {job}", [1])

    @rule(which=st.integers(0, 3), job=st.sampled_from(JOBS))
    def fire(self, which: int, job: str) -> None:
        net = self.chosen(which)
        if TransitionStatuses.of(net, job).enabling.enabled:
            asyncio.run(NetOperations.fire(net, job))

    @rule(which=st.integers(0, 3), launches=st.booleans())
    def end(self, which: int, launches: bool) -> None:
        net = self.chosen(which)
        waiting = [*NetOperations.firings_reserved(net), *NetOperations.firings_between_tries(net)]
        if waiting and launches and waiting[0].transition == "Book" and "Book" not in net.switched_off:
            asyncio.run(NetOperations.launch(net, firing=waiting[0].firing))
        elif waiting:
            asyncio.run(NetOperations.cancel(net, firing=waiting[0].firing))

    @rule(which=st.integers(0, 3), job=st.sampled_from(JOBS), on=st.booleans())
    def switch(self, which: int, job: str, on: bool) -> None:
        (NetOperations.switch_on if on else NetOperations.switch_off)(self.chosen(which), job)

    @rule(which=st.integers(0, 3), open=st.booleans())
    def open_or_close(self, which: int, open: bool) -> None:
        NetParams.set(self.chosen(which), "open", open)

    @rule(which=st.integers(-1, 3), stepping=st.sampled_from(RULES))
    def change_the_rule(self, which: int, stepping: Any) -> None:
        if which < 0:
            self.yard.place("Cars").stepping = stepping
        else:
            self.nets[which * 2 % len(self.nets)].place("Hitch").stepping = stepping

    @rule(name=st.sampled_from(("Leave", "Return")))
    def move(self, name: str) -> None:
        if TransitionStatuses.of(self.yard, name).enabling.enabled:
            asyncio.run(NetOperations.fire(self.yard, name))

    @rule()
    def step(self) -> None:
        asyncio.run(NetOperations.step(self.yard))

    @invariant()
    def the_key_is_what_a_plain_walk_finds(self) -> None:
        yard: Optional[Net] = getattr(self, "yard", None)
        if yard is None:
            return
        keys: dict[str, list[bool]] = {}
        for name in ("Cars", "Road"):
            place = yard.place(name)
            keys[name] = [
                not plainly_under_way(car) and (place.stepping == "passive" or not plainly_enabled(car)) for car in place.tokens
            ]
            found = [match.token for match in Query.matches(yard, QUIESCENT, places=[name])]
            assert [any(car is each for each in found) for car in place.tokens] == keys[name]
        statuses = TransitionStatuses.of_net(yard)
        assert statuses["Leave"].enabling.enabled == any(keys["Cars"])


TestStory = Story.TestCase
TestStory.settings = settings(stateful_step_count=20)
