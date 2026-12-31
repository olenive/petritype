"""A subnet that read arcs read whole (``rules/nets-inside-nets.md`` 5 and 21) after any story of a harbour, its
ship's hold and a box in the hold: which transitions can launch, which wait and for which firings, who may
change the hold, and which nets are held still, equal a plain reckoning. The reckoning goes by the arcs
that each job declares and by the firings that the story has under way.

A firing stays reserved, in flight or between tries until the story ends it. The harbour checks what it keeps
at every use (``NetOperations.check_kept_answers``) in half of the stories."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime
import inspect
from typing import Any, Optional

import pytest
from hypothesis import settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from petritype import (
    Arcs, Clock, Filters, NestedNets, Net, NetHeldError, NetOperations, Place, Port, SubnetHeldError, SubnetInUseError, SubnetPlace,
    Timings, Transition, TransitionStatuses,
)
from petritype.core.net_components import Firable

pytestmark = pytest.mark.property

NINE = datetime.datetime(2026, 12, 31, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
WAYS = ("reserved", "in flight", "between tries")
HATCH, QUAY = Port("Hold", "Hatch"), Port("Hold", "Quay")


@dataclasses.dataclass(frozen=True)
class Job:
    """What the arcs of a job of the harbour do with the hold: whether it reads it whole, and only while it is
    quiescent, whether it takes from ``Quay``, puts into ``Hatch``, or only reads at ``Quay``."""

    reads: bool = False
    quiescent: bool = False
    takes: bool = False
    puts: bool = False
    looks: bool = False

    @property
    def changes(self) -> bool:
        return self.takes or self.puts

    @property
    def holds(self) -> bool:
        return self.reads or self.changes or self.looks


JOBS = {
    "Sail": Job(reads=True), "Leave": Job(reads=True, quiescent=True), "Load": Job(puts=True), "Lift": Job(takes=True),
    "Unload": Job(reads=True, takes=True, puts=True), "Look": Job(looks=True), "Wave": Job(),
}


@dataclasses.dataclass
class UnderWay:
    name: str
    way: str
    firing: Any
    gate: asyncio.Event


class Story(RuleBasedStateMachine):
    @initialize(
        checks=st.booleans(), quay=st.integers(0, 3), hatch=st.integers(0, 2), driven=st.booleans(),
        ways=st.fixed_dictionaries({name: st.sampled_from(WAYS) for name in (*JOBS, "Stow", "Pack")}),
    )
    def begin(self, checks: bool, quay: int, hatch: int, driven: bool, ways: dict[str, str]) -> None:
        self.loop = asyncio.new_event_loop()
        self.ways, self.driven = ways, driven
        self.gates: dict[str, asyncio.Event] = {}
        self.failed: set[str] = set()
        self.under_way: dict[str, list[UnderWay]] = {"harbour": [], "hold": [], "box": []}
        self.still = False  # whether the hold is held still for a transition that waits, as the last fire left it
        self.box = NetOperations.build([
            Place("Loose", int, port=True), Place("Packed", int),
            self.job("Pack", [Arcs.take("x", "Loose")], [Arcs.output("y", "Packed")]),
        ], exposed=True)
        self.hold = NetOperations.build([
            Place("Hatch", int, [1] * hatch, port=True), Place("Quay", int, [1] * quay, port=True), Place("Crates", int),
            Place("Boxes", Net, [self.box], nested=True),
            self.job("Stow", [Arcs.take("x", "Hatch")], [Arcs.output("y", "Crates")]),
        ], exposed=True)
        self.harbour = NetOperations.build([
            SubnetPlace("Hold", self.hold, autonomous=not driven), Place("Orders", int, [1] * 9), Place("Done", int),
            *[self.of_the_harbour(name, job) for name, job in JOBS.items()],
        ], exposed=True, clock=Clock.simulated(NINE))
        NetOperations.check_kept_answers(self.harbour, checks)

    def of_the_harbour(self, name: str, job: Job) -> Transition:
        inputs: list[Any] = [Arcs.take("x", QUAY) if job.takes else Arcs.read("x", QUAY) if job.looks else Arcs.take("x", "Orders")]
        if job.reads:
            inputs.append(Arcs.read("hold", "Hold", filter=Filters.equal("quiescent", True) if job.quiescent else None))
        return self.job(name, inputs, [Arcs.output("y", HATCH if job.puts else "Done")])

    def job(self, name: str, inputs: list[Any], outputs: list[Any]) -> Transition:
        """A transition whose firing stays under way until the story ends it."""
        way = self.ways[name]
        self.gates[name] = asyncio.Event()

        def at_once(x: int) -> int:
            if way == "between tries" and name not in self.failed:
                self.failed.add(name)
                raise ValueError("nobody is there")
            return x

        async def in_flight(x: int) -> int:
            await self.gates[name].wait()
            return x

        def beside(function: Any) -> Any:
            """``function`` for a job that is handed the hold too."""
            if inspect.iscoroutinefunction(function):
                async def waits(x: int, hold: Net) -> int:
                    return await function(x)

                return waits
            return lambda x, hold: function(x)

        function = in_flight if way == "in flight" else at_once
        if any(arc.name == "hold" for arc in inputs):
            function = beside(function)
        if way == "in flight":
            return Transition(name, function, inputs=inputs, outputs=outputs)
        declared: dict[str, Any] = {"waits_for_launch": True} if way == "reserved" else {
            "tries": 2, "wait_between_tries": Timings.after(MINUTE),
        }
        return Transition(name, function, inline=True, inputs=inputs, outputs=outputs, **declared)

    # --- the plain reckoning ---

    def in_flight_inside(self) -> bool:
        return any(each.way == "in flight" for net in ("hold", "box") for each in self.under_way[net])

    def is_held(self) -> bool:
        return any(JOBS[each.name].holds for each in self.under_way["harbour"])

    def is_read(self) -> bool:
        return any(JOBS[each.name].reads for each in self.under_way["harbour"])

    def is_quiescent(self) -> bool:
        if self.under_way["hold"] or self.under_way["box"]:
            return False
        return self.driven or not (self.hold.place("Hatch").tokens or self.box.place("Loose").tokens)

    def looks(self) -> bool:
        return any(each.name == "Look" for each in self.under_way["harbour"])

    def waited_for(self, name: str) -> list[str]:
        """The jobs of the harbour under way that ``name`` waits for."""
        job = JOBS[name]
        return [each.name for each in self.under_way["harbour"] if (
            job.reads and JOBS[each.name].changes or job.changes and JOBS[each.name].reads
        )]

    def enabled(self, name: str) -> bool:
        """Whether ``name`` has the tokens it needs, whoever uses them, and no firing of its own."""
        job = JOBS[name]
        return not any(each.name == name for each in self.under_way["harbour"]) and not (
            (job.takes or job.looks) and not self.hold.place("Quay").tokens or job.quiescent and not self.is_quiescent()
        )

    def waits(self, name: str) -> bool:
        job = JOBS[name]
        read = job.takes and self.looks() and len(self.hold.place("Quay").tokens) == 1
        return bool(self.waited_for(name)) or job.reads and self.in_flight_inside() or read

    # --- the story ---

    def run(self, coroutine: Any) -> Any:
        return self.loop.run_until_complete(coroutine)

    def began(self, net: str, firing: Any) -> None:
        self.under_way[net].append(UnderWay(firing.transition, self.ways[firing.transition], firing, self.gates[firing.transition]))

    @rule(name=st.sampled_from(tuple(JOBS)))
    def fire(self, name: str) -> None:
        self.failed.discard(name)
        self.gates[name].clear()
        if not self.enabled(name):
            return
        if self.waits(name):
            with pytest.raises(ValueError) as refusal:
                self.run(NetOperations.fire(self.harbour, name))
            if self.waited_for(name) and not (JOBS[name].takes and self.looks()):  # a token in use is told first
                assert isinstance(refusal.value, SubnetInUseError)
                in_the_hold = [each.name for net in ("hold", "box") for each in self.under_way[net] if each.way == "in flight"]
                assert refusal.value.holder in (in_the_hold if JOBS[name].reads and in_the_hold else self.waited_for(name))
            return
        self.began("harbour", self.run(NetOperations.fire(self.harbour, name)))

    @rule(which=st.sampled_from(("Stow", "Pack")))
    def fire_inside(self, which: str) -> None:
        net, name = (self.hold, "hold") if which == "Stow" else (self.box, "box")
        if not net.place("Hatch" if which == "Stow" else "Loose").tokens or self.under_way[name]:
            return
        self.failed.discard(which)
        self.gates[which].clear()
        if self.is_held() or self.still:
            with pytest.raises(SubnetHeldError if self.is_held() else NetHeldError):
                self.run(NetOperations.fire(net, which))
            return
        self.began(name, self.run(NetOperations.fire(net, which)))

    @rule()
    def step(self) -> None:
        """A step of the harbour launches what can launch, and finds which nets are held still."""
        for name in JOBS:
            if not any(each.name == name for each in self.under_way["harbour"]):
                self.failed.discard(name)
                self.gates[name].clear()
        could = {name for name in JOBS if self.enabled(name) and not self.waits(name)}
        launched = [firing.transition for firing in self.run(NetOperations.step(self.harbour))]
        assert set(launched) <= could and bool(launched) == bool(could)
        for name in launched:
            firing = next(
                flight.handle for flight in self.harbour._live.values()
                if flight.transition.name == name and all(flight.handle.id != each.firing.id for each in self.under_way["harbour"])
            )
            self.began("harbour", firing)
        left = [name for name in could - set(launched) if self.enabled(name)]
        assert all(self.waits(name) for name in left), "a step leaves out only what the launches before keep waiting"
        self.still = self.in_flight_inside() and any(self.enabled(name) and JOBS[name].reads for name in JOBS)

    @rule(net=st.sampled_from(("harbour", "hold", "box")), which=st.integers(0, 6))
    def end(self, net: str, which: int) -> None:
        flights = self.under_way[net]
        if not flights:
            return
        each, where = flights[which % len(flights)], {"harbour": self.harbour, "hold": self.hold, "box": self.box}[net]
        if each.way == "in flight":
            each.gate.set()
            self.run(NetOperations.wait(where, [each.firing]))
        elif net != "harbour" and self.is_held():
            with pytest.raises(SubnetHeldError):
                self.run(NetOperations.cancel(where, firing=each.firing.id))
            return
        else:
            self.run(NetOperations.cancel(where, firing=each.firing.id))
        flights.remove(each)

    @rule(place=st.sampled_from(("Hatch", "Quay", "Loose")), puts=st.booleans())
    def write(self, place: str, puts: bool) -> None:
        net = self.box if place == "Loose" else self.hold
        if not puts and not net.place(place).tokens:
            return
        before = list(net.place(place).tokens)
        try:
            NestedNets.put(net, place, [1]) if puts else NestedNets.take(net, place)
        except SubnetHeldError:
            assert self.is_held() and list(net.place(place).tokens) == before
        else:
            assert not self.is_held()

    @rule(driven=st.booleans())
    def change_who_is_driven(self, driven: bool) -> None:
        self.harbour.place_named("Hold").autonomous = not driven
        self.driven = driven

    @invariant()
    def each_job_stands_as_a_plain_reckoning_has_it(self) -> None:
        harbour: Optional[Net] = getattr(self, "harbour", None)
        if harbour is None:
            return
        statuses = TransitionStatuses.of_net(harbour)
        for name in JOBS:
            enabling = statuses[name].enabling
            assert enabling.enabled is self.enabled(name), name
            if enabling.enabled:
                assert enabling.waiting_for_free_token is self.waits(name), name
        readers = [each for each in self.under_way["harbour"] if JOBS[each.name].reads]
        changers = [each for each in self.under_way["harbour"] if JOBS[each.name].changes]
        assert not readers or all(each is readers[0] and len(readers) == 1 for each in changers)
        assert not (self.is_read() and self.in_flight_inside())
        if not self.is_held():
            assert (Firable.holder(self.hold) is not None) is self.still
            assert (Firable.holder(self.box) is not None) is self.still

    def teardown(self) -> None:
        if not hasattr(self, "loop"):
            return
        for gate in self.gates.values():
            gate.set()
        for net, where in (("hold", self.hold), ("box", self.box), ("harbour", self.harbour)) if hasattr(self, "harbour") else ():
            in_flight = [each.firing for each in self.under_way[net] if each.way == "in flight"]
            if in_flight:
                self.run(NetOperations.wait(where, in_flight))
        self.loop.close()


TestStory = Story.TestCase
TestStory.settings = settings(stateful_step_count=25)
