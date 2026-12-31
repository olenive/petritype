"""The ``held`` lines of a net say who holds it, and the room that a firing has in it, as the state of the net does
(PROTOCOL.md §7.1, §12.3), through every try of a firing that holds it (``rules/firing.md`` 18, 26).

The net is a harbour. ``Sail`` holds a ship, a net that a token carries, or reads the whole subnet of ``Ship``, and has two
tries. Its function goes on past its limit, so that it is abandoned, until the test lets it return. ``Watch`` reads the same
ship beside it. In some stories the harbour is a net that a token carries, and ``Tow`` moves that token from ``Field`` to
``Yard``.

No test waits by time: the clock and the source of real time stand still until a test moves them, and each call of a
function waits at a gate of its own."""

import asyncio
import datetime
import re
import threading
from collections import defaultdict
from typing import Any, Callable, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, ManualTime, Net, NetOperations, PassOn, Place, SubnetPlace, Timings, Transition, petri_net,
)
from petritype.core.events import Port
from petritype.core.net_components import PlaceLimits
from harbour import NINE
from tests.firing_helpers import after_its_turn
from tests.test_runner_owner import Harness, result

pytestmark = pytest.mark.asyncio

MINUTE = datetime.timedelta(minutes=1)
HALF = datetime.timedelta(seconds=30)
STANDING = {"kind": "simulated", "start": "2026-12-31T09:00:00.000Z", "rate": 0}
# Lines that tell no event of the library's.
NO_EVENT = {"held", "enabled", "clock", "idle", "execution_started", "execution_stopped"}


class Gates:
    """A transition function, each of whose calls waits at a gate of its own."""

    def __init__(self, gives: Callable[[Any], Any]) -> None:
        self.gives, self.calls = gives, 0
        self.begun: dict[int, threading.Event] = defaultdict(threading.Event)
        self.open: dict[int, threading.Event] = defaultdict(threading.Event)

    def called(self, ship: Any) -> Any:
        self.calls += 1
        number = self.calls
        self.begun[number].set()
        assert self.open[number].wait(10), "the test never opened the gate"
        return self.gives(ship)

    async def has_begun(self, number: int) -> None:
        assert await asyncio.to_thread(self.begun[number].wait, 10), f"call {number} never began"


class Reader:
    """A reader of the lines. It takes the state of each net it follows once, and then keeps who holds the net, the room
    that is coming to its place ``Hatch``, its path and its stamp by the lines of the net alone."""

    def __init__(self) -> None:
        self.nets: dict[str, dict[str, Any]] = {}

    @staticmethod
    def of(state: dict) -> dict[str, Any]:
        return {
            "held_by": state.get("held_by", []), "coming": state["marking"]["places"]["Hatch"]["coming"],
            "path": state["path"], "marking_stamp": state["marking_stamp"],
        }

    def read(self, line: dict) -> None:
        nested_id = line["params"].get("nested_id")
        if line.get("method") != "nested" or nested_id not in self.nets:
            return
        known, event = self.nets[nested_id], line["params"]["event"]
        known["path"] = line["params"]["path"]
        if event["method"] == "enabled":
            return
        assert event["params"]["marking_stamp"] == known["marking_stamp"] + 1, line
        known["marking_stamp"] += 1
        if event["method"] == "held":
            known["held_by"] = event["params"]["held_by"]
            for place in event["params"].get("places", []):
                assert place["place"] == "Hatch"
                known["coming"] = place["coming"]


class Wire(Harness):
    """A net on the wire, and a ``Reader`` of its lines. After the lines of each event the reader knows what the library
    says of each net at that event, and after each answer what the state of the net says."""

    def __init__(self, build: Callable[[], Net]) -> None:
        self.source = ManualTime(NINE)
        super().__init__(petri_net(name="harbour")(build), real_time=self.source)
        self.reader = Reader()
        self.ships: dict[str, Net] = {}
        self.events: list[tuple[str, dict[str, tuple]]] = []
        self.told: list[tuple[str, list[dict], Optional[int]]] = []

    @property
    def net(self) -> Net:
        assert self.owner._loaded is not None
        return self.owner._loaded.outer.net

    async def follows(self, ships: list[Net]) -> None:
        """Take the state of each of ``ships`` once, and follow it by its lines from here on."""
        self.ships = {str(ship.net_id): ship for ship in ships}
        self.reader.nets = {nested_id: Reader.of(await self.state(nested_id)) for nested_id in self.ships}
        self.events.clear()
        NetOperations.observe(self.net, self._at_event)

    async def state(self, nested_id: str) -> dict:
        return result(await Harness.send(self, "get_state", {"nested_id": nested_id}, land=False))

    def _said(self, ship: Net) -> tuple[list[dict], int]:
        """Who holds ``ship`` now and what is coming to its hatch, by the library's own answers. ``Tow`` holds the net
        that the ship is in, which the state of the ship does not say."""
        holders = []
        for holder in NetOperations.net_held_by(ship):
            if holder.transition == "Tow":
                continue
            entry: dict[str, Any] = {"firing": holder.firing, "transition": holder.transition}
            if holder.net is not self.net:
                entry["nested_id"] = str(holder.net.net_id)
            entry.update({name: True for name in ("reserved", "between_tries") if getattr(holder, name)})
            holders.append(entry)
        return holders, PlaceLimits.holding(ship, "Hatch").coming

    def _at_event(self, event: Any, _path: Any, _net: Net) -> None:
        method = re.sub(r"(?<!^)(?=[A-Z])", "_", type(event).__name__).lower()
        self.events.append((method, {nested_id: self._said(ship) for nested_id, ship in self.ships.items()}))

    async def send(self, method: str, params: Any = None, **_more: Any) -> list[dict]:
        return await self.follow(await super().send(method, params, land=False))

    async def land(self, **_more: Any) -> list[dict]:
        """What the net waited for has come: the runner hands its latest wait back."""
        for launch in self.pending[:-1]:
            launch.coroutine.close()
        self.pending = self.pending[-1:]
        return await self.follow(await super().land(again=False))

    async def returned(self) -> list[dict]:
        """The function abandoned first has returned, and the runner is told so."""
        returned = await asyncio.wait_for(self.returning.pop(0), 10)
        return await self.follow(await self._follow(await self.owner.function_returned(returned), False))

    async def follow(self, lines: list[dict]) -> list[dict]:
        """The reader reads ``lines``. What it knows is compared as the lines of each event end, and with each state
        at the end. A net around that has moved tells the new path of a net in it, so that path is compared where
        a line of the net itself has told it."""
        after: Optional[tuple[str, dict[str, tuple]]] = None
        heard: set[str] = set()
        for line in lines:
            if "method" not in line:
                # A step while an abandoned function goes on lands what is due, and is refused.
                assert line.get("error", {}).get("code") in (None, "function_still_running"), line
                continue
            said = line["params"]["event"] if line["method"] == "nested" else line
            if said["method"] == "held":
                assert after is not None, line
                self.told.append((after[0], said["params"]["held_by"], said["params"].get("places", [{}])[0].get("coming")))
                heard.add(line["params"]["nested_id"])
            else:
                # Functions whose return one call finds let go together, before the first of them is told.
                if (after or ("",))[0] != "function_returned" or said["method"] != "function_returned":
                    self._agrees(after)
                after = None
            if said["method"] not in NO_EVENT:
                after = self.events.pop(0)
                assert after[0] == said["method"], (after[0], line)
            self.reader.read(line)
        self._agrees(after)
        assert self.events == [], "an event had no line"
        for nested_id in self.ships:
            state = Reader.of(await self.state(nested_id))
            if nested_id not in heard:
                self.reader.nets[nested_id]["path"] = state["path"]
            assert self.reader.nets[nested_id] == state, "the lines and the state differ"
        return lines

    def _agrees(self, after: Optional[tuple[str, dict[str, tuple]]]) -> None:
        if after is None:
            return
        method, said = after
        for nested_id, expected in said.items():
            known = self.reader.nets[nested_id]
            assert (known["held_by"], known["coming"]) == expected, f"after {method}"


HOLDS = ("reads", "takes", "reads at a port", "reads the whole subnet")


class Voyage:
    """The harbour, and what happens to it, one method for each step of a story. ``holds`` says what ``Sail`` does with
    the ship."""

    def __init__(self, holds: str, fleet: bool = False, **declared: Any) -> None:
        self.holds, self.fleet, self.declared = holds, fleet, declared
        self.sail = Gates(PassOn if holds == "takes" else lambda ship: None)
        self.watch, self.tow = Gates(lambda ship: None), Gates(PassOn)
        self.wire = Wire(self.outermost if fleet else self.harbour)

    def harbour(self) -> Net:
        ship = NetOperations.build([Place("Hatch", str, port=True, capacity=1)], exposed=True)
        at_port = self.holds == "reads at a port"
        berths = Place("Ships", Net, [ship], nested=True, autonomous=False, port=at_port)
        where: Any = Port("Dock", "Ships") if at_port else "Ships"
        place = SubnetPlace("Ships", ship) if self.holds == "reads the whole subnet" \
            else SubnetPlace("Dock", NetOperations.build([berths], exposed=True)) if at_port else berths
        takes = self.holds == "takes"
        return NetOperations.build([
            place, Place("Berth", Net, nested=True, autonomous=False),
            Transition(
                "Sail", lambda ship: self.sail.called(ship),
                inputs=[Arcs.take("ship", where, reaches=[Arcs.reach("Hatch", at_most=1)]) if takes else Arcs.read("ship", where)],
                outputs=[Arcs.output("ship", "Berth", passes_on="ship")] if takes else [],
                tries=2, wait_between_tries=Timings.after(MINUTE), real_time_limit=60.0, **self.declared,
            ),
            Transition("Watch", lambda ship: self.watch.called(ship), inputs=[Arcs.read("ship", where)], real_time_limit=600.0),
        ], exposed=True)

    def outermost(self) -> Net:
        return after_its_turn(NetOperations.build([
            Place("Field", Net, [self.harbour()], nested=True), Place("Yard", Net, nested=True),
            Transition("Tow", lambda harbour: self.tow.called(harbour), inputs=[Arcs.take("harbour", "Field")],
                       outputs=[Arcs.output("harbour", "Yard", passes_on="harbour")]),
        ], exposed=True))

    def ship(self) -> Net:
        around = self.wire.net
        if self.fleet:
            [around] = around.place("Field").tokens
        if self.holds == "reads at a port":
            around = around.subnet("Dock")
            assert around is not None
        found = around.subnet("Ships") if self.holds == "reads the whole subnet" else around.place("Ships").tokens[0]
        assert found is not None
        return found

    async def goes(self, story: str) -> None:
        await Harness.send(self.wire, "load", {"net": "harbour", "params": {}, "threads": 4, "clock": STANDING}, land=False)
        for transition in (("Tow",) if self.fleet else ("Watch",)):  # each launches where the story says so alone
            await Harness.send(self.wire, "switch_off", {"transition": transition}, land=False)
        await self.wire.follows([self.ship()])
        for step in story.split(", "):
            await getattr(self, step.replace(" ", "_"))()

    def let_go(self) -> None:
        for gates in (self.sail, self.watch, self.tow):
            for number in range(1, 5):
                gates.open[number].set()
        for each in (*[launch.coroutine for launch in self.wire.pending], *self.wire.returning):
            each.close()

    # --- the steps ---

    async def it_sails(self) -> None:
        await self.wire.send("fire", {} if self.fleet else {"transition": "Sail"})
        await self.sail.has_begun(1)

    async def it_is_reserved(self) -> None:
        await self.wire.send("fire", {"transition": "Sail"})

    async def it_is_launched(self) -> None:
        await self.wire.send("launch", {"transition": "Sail"})
        await self.sail.has_begun(1)

    async def another_watches(self) -> None:
        await self.wire.send("switch_on", {"transition": "Watch"})
        await self.wire.send("fire", {"transition": "Watch"})
        await self.wire.send("switch_off", {"transition": "Watch"})
        await self.watch.has_begun(1)

    async def the_other_lands(self) -> None:
        self.watch.open[1].set()
        await self.wire.land()

    async def the_limit_passes(self) -> None:
        self.wire.source.move_on(MINUTE)
        await self.wire.land()

    async def the_limit_passes_on_the_way(self) -> None:
        """Nothing lands or fails in the harbour while ``Tow`` holds it."""
        self.wire.source.move_on(MINUTE)

    async def every_limit_passes(self) -> None:
        self.wire.source.move_on(10 * MINUTE)
        await self.wire.land()

    async def the_function_returns(self) -> None:
        self.sail.open[self.sail.calls].set()
        await self.wire.returned()

    async def the_other_function_returns(self) -> None:
        self.watch.open[1].set()
        await self.wire.returned()

    async def both_functions_return(self) -> None:
        records = AbandonedFunctions.of(self.wire.net)
        assert len(records) == 2
        self.sail.open[self.sail.calls].set()
        self.watch.open[1].set()
        for record in records:
            await asyncio.wait_for(AbandonedFunctions.returned(record), 10)
        await self.wire.send("get_state")

    async def the_next_try_is_due(self) -> None:
        await self.wire.send("advance", {"by": 60})
        await self.wire.send("step")

    async def the_next_try_begins(self) -> None:
        await self.the_next_try_is_due()
        await self.sail.has_begun(2)

    async def the_deadline_passes(self) -> None:
        await self.wire.send("switch_off", {"transition": "Sail"})  # it sails once
        await self.wire.send("advance", {"by": 30})
        await self.wire.send("step")

    async def it_is_cancelled(self) -> None:
        await self.wire.send("cancel", {"firing": 1})

    async def the_program_cancels_everything(self) -> None:
        await NetOperations.cancel_in_flight(self.wire.net)
        await self.wire.send("switch_off", {"transition": "Sail"})  # the runner tells what the program did with its own next change

    async def it_lands(self) -> None:
        await self.sail.has_begun(self.sail.calls)
        self.sail.open[self.sail.calls].set()
        await self.wire.land()

    async def the_harbour_is_reset(self) -> None:
        await Harness.send(self.wire, "reset", land=False)
        await self.wire.follows([self.ship()])

    async def the_harbour_is_towed(self) -> None:
        await self.wire.send("switch_on", {"transition": "Tow"})
        await self.wire.send("fire", {"transition": "Tow"})
        await self.wire.send("switch_off", {"transition": "Tow"})
        await self.tow.has_begun(1)

    async def the_harbour_arrives(self) -> None:
        self.tow.open[1].set()
        await self.wire.land()


# What happens, from the first launch until nothing holds the ship.
STORIES = {
    "the second try lands": "it sails, the limit passes, the function returns, the next try begins, it lands",
    "the second try runs out too":
        "it sails, the limit passes, the function returns, the next try begins, the limit passes, the function returns",
    "a try comes due as its function goes on": "it sails, the limit passes, the next try is due, the function returns, it lands",
    "cancelled between tries as its function goes on": "it sails, the limit passes, it is cancelled, the function returns",
    "cancelled between tries": "it sails, the limit passes, the function returns, it is cancelled",
    "the program cancels it between tries as its function goes on":
        "it sails, the limit passes, the program cancels everything, the function returns",
    "the program cancels it between tries": "it sails, the limit passes, the function returns, the program cancels everything",
    "the program cancels it in flight": "it sails, the program cancels everything, the function returns",
    "the program cancels its second try":
        "it sails, the limit passes, the function returns, the next try begins, the program cancels everything, the function returns",
}


async def told_alike(story: str, holds: str, **more: Any) -> list[tuple[str, list[dict], Optional[int]]]:
    """``story`` told on the wire, where the lines and the state agree from the first line to the last."""
    voyage = Voyage(holds, **more)
    try:
        await voyage.goes(story)
        [(nested_id, ship)] = voyage.wire.ships.items()
        assert NetOperations.net_held_by(ship) == () and voyage.wire.reader.nets[nested_id]["held_by"] == []
        return voyage.wire.told
    finally:
        voyage.let_go()


@pytest.mark.parametrize("holds", HOLDS)
@pytest.mark.parametrize("story", STORIES)
async def test_the_held_lines_and_the_state_say_the_same_through_every_try(story: str, holds: str):
    await told_alike(STORIES[story], holds)


SAILS = {"firing": 1, "transition": "Sail"}
WAITS = {**SAILS, "between_tries": True}


@pytest.mark.parametrize(("story", "holds", "told"), [
    ("the second try lands", "takes", [
        ("launched", [SAILS], 1), ("try_failed", [WAITS], None), ("try_launched", [SAILS], None), ("landed", [], 0),
    ]),
    ("the second try lands", "reads the whole subnet", [("try_failed", [WAITS], None), ("function_returned", [], None)]),
    ("cancelled between tries as its function goes on", "takes", [
        ("launched", [SAILS], 1), ("try_failed", [WAITS], None), ("failed", [SAILS], 0), ("function_returned", [], None),
    ]),
    ("cancelled between tries as its function goes on", "reads", [
        ("launched", [SAILS], None), ("try_failed", [WAITS], None), ("failed", [SAILS], None), ("function_returned", [], None),
    ]),
    ("the second try runs out too", "reads", [
        ("launched", [SAILS], None), ("try_failed", [WAITS], None), ("try_launched", [SAILS], None), ("function_returned", [], None),
    ]),
])
async def test_a_held_line_is_told_where_who_holds_the_net_or_the_room_there_changes(story: str, holds: str, told: list):
    """The return of the first try's function changes neither for a ship that a token carries: the firing between
    tries holds it still."""
    assert await told_alike(STORIES[story], holds) == told


@pytest.mark.parametrize("holds", HOLDS)
async def test_a_function_of_the_net_before_a_reset_holds_no_ship_of_the_net_after_it(holds: str):
    told = await told_alike("it sails, the limit passes, the harbour is reset, the function returns", holds)
    assert "function_returned" not in [event for event, _held_by, _coming in told]


@pytest.mark.parametrize("holds", HOLDS)
@pytest.mark.parametrize("story", [
    "it sails, the limit passes, the deadline passes, the function returns",
    "it sails, the limit passes, the function returns, the deadline passes",
    "it sails, the deadline passes, the function returns",
])
async def test_the_held_lines_and_the_state_say_the_same_as_a_deadline_passes(story: str, holds: str):
    await told_alike(story, holds, net_time_deadline=Timings.after(HALF))


@pytest.mark.parametrize("holds", HOLDS)
@pytest.mark.parametrize("story", [
    "it is reserved, it is cancelled",
    "it is reserved, it is launched, the limit passes, the function returns, the next try begins, it lands",
])
async def test_the_held_lines_and_the_state_say_the_same_of_a_reservation(story: str, holds: str):
    await told_alike(story, holds, waits_for_launch=True)


@pytest.mark.parametrize("holds", [each for each in HOLDS if each != "takes"])
@pytest.mark.parametrize("story", [
    "it sails, another watches, the limit passes, the other lands, the function returns, the next try begins, it lands",
    "it sails, another watches, the limit passes, the function returns, the next try begins, the other lands, it lands",
    "it sails, another watches, the limit passes, it is cancelled, the other lands, the function returns",
    "it sails, another watches, every limit passes, the function returns, the other function returns, it is cancelled",
    "it sails, another watches, every limit passes, both functions return, the next try begins, it lands",
    "it sails, another watches, every limit passes, it is cancelled, both functions return",
])
async def test_the_held_lines_and_the_state_say_the_same_beside_a_second_reader(story: str, holds: str):
    await told_alike(story, holds)


@pytest.mark.parametrize("holds", HOLDS)
@pytest.mark.parametrize("story", [
    "it sails, the limit passes, the function returns, the harbour is towed, the harbour arrives, the next try begins, it lands",
    "it sails, the harbour is towed, the limit passes on the way, the harbour arrives, the function returns, the next try begins, it lands",
    "it sails, the limit passes, the function returns, the harbour is towed, the next try is due, the harbour arrives, it lands",
])
async def test_the_held_lines_and_the_state_say_the_same_as_the_net_around_the_ship_is_moved(story: str, holds: str):
    await told_alike(story, holds, fleet=True)
