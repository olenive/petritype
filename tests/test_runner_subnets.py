"""The protocol runner over subnet places and port places (PROTOCOL.md §12.7),
driven through ``Owner`` directly: what the shared transcript
``09_subnet_places.json`` cannot show, chiefly the rule on stamps in each of its
cases, keys and filters on a port, two depths, a subnet inside a token's net and a
token's net inside a port, and the reads that wait or are served from a snapshot
while a firing touches a port.
"""

from copy import deepcopy
import asyncio
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from petritype import ManualTime, petri_net  # noqa: E402
from petritype.core.events import Port  # noqa: E402
from petritype.core.net_components import (  # noqa: E402
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)
from petritype.core.serialisation import Templates  # noqa: E402
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.process import Gauges  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402
from petritype.runtime import ControlSpec, Extend, SetTokens  # noqa: E402
from examples.subnet_places.levels import Hero, level, levels  # noqa: E402

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 11, 21, 9, 0, 0, tzinfo=timezone.utc)
L1, L2 = [{"place": "Level 1"}], [{"place": "Level 2"}]
construct = NetOperations.build
# The thread limit every net is loaded with.
THREADS = 4
# The gate the transition functions of this file's nets wait at on their threads: open, but
# while a test holds a transition function in flight (``held_fire``), so that it cannot
# return meanwhile.
HELD = threading.Event()
HELD.set()


class Harness:
    """Assigns ids "1", "2", ... and follows every launch the owner hands out, in the
    order handed out, landing each as its wait ends, unless told not to: then the
    launches are held, oldest first, for ``land``."""

    def __init__(self, *factories):
        # The runner's source of real time, moved by no one: two reads of one state
        # tell one reading of the net's clock.
        self.owner = Owner(Registry.from_factories(factories), real_time=ManualTime(NOW))
        self.next_id = 0
        self.pending: list = []  # launches held back by ``land=False``, oldest first

    async def send(self, method, params=None, *, land=True):
        self.next_id += 1
        request = {"id": str(self.next_id), "method": method, "params": params or {}}
        return await self._follow(await self.owner.handle(request), land)

    async def land(self):
        """Await the oldest held launch and hand its landing back, then follow what is
        handed out and what is still held."""
        assert self.pending, "nothing in flight"
        landing = await self.pending.pop(0).coroutine
        out = await self.owner.completed(landing)
        out.launches[:0] = self.pending
        self.pending = []
        return await self._follow(out, True)

    async def _follow(self, out, land):
        lines = list(out.lines)
        queue = list(out.launches)
        if not land:
            self.pending.extend(queue)
            return lines
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines


def result(lines):
    assert "result" in lines[-1], lines
    return lines[-1]["result"]


def fired(lines):
    """The one firing a ``fire`` answered with (PROTOCOL.md §6.3)."""
    [firing] = result(lines)["firings"]
    return firing


def error(lines):
    assert "error" in lines[-1], lines
    return lines[-1]["error"]["code"]


def outer(lines, method):
    """The params of the loaded net's own notifications called ``method``."""
    return [line["params"] for line in lines if line.get("method") == method]


def inner(lines, method=None):
    """``(wrapper params, event params)`` of each ``nested`` line, of one method if given."""
    return [
        (line["params"], line["params"]["event"]["params"]) for line in lines
        if line.get("method") == "nested" and (method is None or line["params"]["event"]["method"] == method)
    ]


def sequence(lines):
    """Each line as ``method`` or ``nested:method``, and ``result`` or ``error``."""
    return [
        f"nested:{line['params']['event']['method']}" if line.get("method") == "nested"
        else line.get("method") or ("result" if "result" in line else "error")
        for line in lines
    ]


async def loaded(*factories, net, params=None):
    harness = Harness(*factories)
    await harness.send("load", {"net": net, "params": params or {}, "threads": THREADS})
    return harness


async def nested_id(harness, path):
    return result(await harness.send("get_state", {"path": path}))["nested_id"]


def heartbeat(harness):
    """The params of the ``heartbeat`` the process would write now (PROTOCOL.md §7.2)."""
    return Gauges.of(harness.owner).heartbeat()["params"]


def named(beat):
    """The firing a heartbeat names, ``longest``, with no ``path`` or ``nested_id``
    for one of the loaded net."""
    assert beat["in_flight"] == 1 and beat["abandoned"] == 0, beat
    return beat["longest"]


async def held_fire(harness):
    """One ``fire`` that waits, its transition function held on its thread
    (``HELD`` closed) while the heartbeat is read, then let go: the heartbeat
    meanwhile, and the firing as the answer gives it once it has landed."""
    HELD.clear()
    lines = await harness.send("fire", {"wait": True}, land=False)
    beat = heartbeat(harness)
    HELD.set()
    lines += await harness.land()
    return beat, fired(lines)


def names_no_function(beat):
    """Nothing in flight: no ``longest``."""
    return set(beat) == {"reserved", "between_tries", "in_flight", "abandoned", "marking_stamp", "running", "running_stamp"} \
        and beat["in_flight"] == 0


# --- a world of knights with keys, a firing that changes one in a port and a control that clears it ---


class Knight(BaseModel):
    name: str
    role: str


KEYS = ("name", "role")


def keyed_level() -> Net:
    return construct([
        Place("Lobby", Knight, port=True, keys=KEYS),
        Place("Exit Hall", Knight, port=True, keys=KEYS),
    ], template="Keyed Level")


def walks(knight: Knight) -> Knight:
    return knight


def promote(tick: int, knight: Knight) -> Knight:
    return knight.model_copy(update={"role": "Lord"})


def clear_lobby(_clicked):
    return SetTokens(Port("Level", "Lobby"), [])


KNIGHTS = {knight.name: knight for knight in (
    Knight(name="Ada", role="Knight"), Knight(name="Bo", role="Mage"), Knight(name="Cy", role="Bard"),
)}


def send_to(port: str):
    """A control's command: a copy of the knight the press names, put at the level's
    ``port``. The world is encapsulated, so a knight from outside it comes in by one of its
    own controls, or enters at its door."""
    def to_command(name: str):
        return Extend(Port("Level", port), [KNIGHTS[name].model_copy()])
    return to_command


@petri_net(
    name="keyed-world", description="Knights enter a level whose ports are keyed",
    controls=lambda: {
        "clear": ControlSpec("Level", "button", "Clear the lobby", clear_lobby),
        "admit": ControlSpec("Level", "select", "A knight into the lobby", send_to("Lobby"),
                             {"options": list(KNIGHTS)}),
        "release": ControlSpec("Level", "select", "A knight into the exit hall", send_to("Exit Hall"),
                               {"options": list(KNIGHTS)}),
    },
)
def keyed_world() -> Net:
    return construct([
        Place("Door", Knight, [Knight(name="Ada", role="Knight"), Knight(name="Bo", role="Mage")], keys=KEYS),
        Place("Ticks", int, [1]),
        SubnetPlace("Level", keyed_level()),
        Transition(
            "Enter", walks,
            inputs=[Arcs.take("knight", "Door")],
            outputs=[Arcs.output("lobby", Port("Level", "Lobby"))],
        ),
        Transition(
            "Promote", promote,
            inputs=[Arcs.take("tick", "Ticks"), Arcs.take("knight", Port("Level", "Lobby"))],
            outputs=[Arcs.output("knight", Port("Level", "Lobby"))],
        ),
    ])


# --- a tower: a floor, the subnet of the world, holding a room, the subnet of the floor ---------


def let_go() -> None:
    """Wait at ``HELD``, as each transition function of the nets below does before it returns."""
    assert HELD.wait(5), "the test never let the transition function go"


def moves(hero: Hero) -> Hero:
    let_go()
    return hero


def gather(hero: Hero, guest: Hero) -> Hero:
    return hero


def room() -> Net:
    return construct([
        Place("Den", Hero, port=True),
        Place("Seat", Hero),
        Transition("Sit", moves, inputs=[Arcs.take("hero", "Den")], outputs=[Arcs.output("seat", "Seat")]),
    ], template="Room")


def floor(room_stepping: str) -> Net:
    """``Gather`` takes from the floor's own port and from a port of its room, so its
    ``launched`` tells a change on both sides at once; it is declared first, and
    fires only once a hero waits in the room's den and another in the lobby."""
    return construct([
        Place("Lobby", Hero, port=True),
        SubnetPlace("Room", room(), stepping=room_stepping),
        Place("Hall", Hero),
        Transition(
            "Gather", gather,
            inputs=[Arcs.take("hero", "Lobby"), Arcs.take("guest", Port("Room", "Den"))],
            outputs=[Arcs.output("hall", "Hall")],
        ),
        Transition(
            "Go In", moves,
            inputs=[Arcs.take("hero", "Lobby")],
            outputs=[Arcs.output("den", Port("Room", "Den"))],
        ),
    ], template="Floor")


@petri_net(name="tower", description="Heroes enter a floor and its room")
def tower(room: str = "passive") -> Net:
    return construct([
        Place("Door", Hero, [Hero(name="Ada", xp=0, fought=False), Hero(name="Bo", xp=0, fought=False)]),
        SubnetPlace("Floor", floor(room)),
        Transition(
            "Enter", moves,
            inputs=[Arcs.take("hero", "Door")],
            outputs=[Arcs.output("lobby", Port("Floor", "Lobby"))],
        ),
    ])


FLOOR = [{"place": "Floor"}]
ROOM = [{"place": "Floor"}, {"place": "Room"}]


# --- a subnet inside a token's net: ships in a harbour, each with a hold ------------------------


def stow(cargo: str) -> str:
    let_go()
    return cargo


def scrap(ship: Net) -> str:
    let_go()
    return "scrap"


def _hold() -> Net:
    return construct([
        Place("Bay", str, port=True),
        Place("Deep", str),
        Transition("Stow", stow, inputs=[Arcs.take("cargo", "Bay")], outputs=[Arcs.output("deep", "Deep")]),
    ], template="Runner Hold")


def _ship() -> Net:
    return construct([
        Place("Deck", str, ["crate"]),
        SubnetPlace("Hold", hold()),
        Transition(
            "Load", stow,
            inputs=[Arcs.take("cargo", "Deck")],
            outputs=[Arcs.output("bay", Port("Hold", "Bay"))],
        ),
    ], template="Runner Ship")


hold = Templates.register("Runner Hold", _hold)
ship = Templates.register("Runner Ship", _ship)


@petri_net(name="harbour", description="A ship loads its hold, then goes for scrap")
def harbour() -> Net:
    return construct([
        Place("Harbour", Net, [ship()], nested=True, port=True),  # where the runner injects
        Place("Scrapyard", str),
        Transition(
            "Scrap", scrap,
            inputs=[Arcs.take("ship", "Harbour")],
            outputs=[Arcs.output("scrapyard", "Scrapyard")],
        ),
    ])


# --- a token's net inside a port: a worker hired onto a yard's bench -----------------------------


def work(job: int) -> int:
    let_go()
    return job


def hire(worker: Net) -> Net:
    let_go()
    return worker


def worker() -> Net:
    return construct([
        Place("Todo", int, [7]),
        Place("Done", int),
        Transition("Work", work, inputs=[Arcs.take("job", "Todo")], outputs=[Arcs.output("done", "Done")]),
    ], template="Runner Worker")


@petri_net(name="yard", description="A worker is hired onto the yard's bench and works there")
def yard_world() -> Net:
    yard = construct([Place("Bench", Net, nested=True, port=True)], template="Runner Yard")
    return construct([
        Place("Pool", Net, [worker()], nested=True, stepping="passive"),
        SubnetPlace("Yard", yard),
        Transition(
            "Hire", hire,
            inputs=[Arcs.take("worker", "Pool")],
            outputs=[Arcs.output("bench", Port("Yard", "Bench"))],
        ),
    ])


@petri_net(name="levels-eve", description="Two levels, the second with heroes in it from its definition")
def levels_eve() -> Net:
    """The two levels, with Eve in level 2's arena and three heroes in its lobby
    from the level's definition: the world and its levels are encapsulated, so a token
    from outside reaches only their ports, and the world, which marks none, takes
    none."""
    second = construct([
        Place("Lobby", Hero, [Hero(name=name, xp=0, fought=False) for name in ("Bram", "Cato", "Dara")], port=True),
        Place("Arena", Hero, [Hero(name="Eve", xp=0, fought=False)]),
        Place("Exit Hall", Hero, port=True),
    ], template="Level")
    return construct([
        Place("Door", Hero),
        SubnetPlace("Level 1", level()),
        SubnetPlace("Level 2", second),
        Place("Outside", Hero),
    ])


@petri_net(name="exposed-levels", description="The world of the two levels, declared exposed")
def exposed_levels() -> Net:
    """The net ``levels``, declared exposed: an encapsulated world shields its levels
    from outside, so an inject addressed to a level, by path, lands at the
    level's port only when the world around it is exposed."""
    world = levels()
    return construct(
        [*(deepcopy(place) for place in world.places), *world.transitions], record_events=True, exposed=True,
    )


@petri_net(name="booked-level", description="A hero's entry into a level, reserved until launched")
def booked_level() -> Net:
    """An exposed world whose ``Enter`` waits for its launch, a hero for the lobby of
    ``Level 1``: reserved, it holds the level still."""
    return construct([
        Place("Door", Hero, [Hero(name="Bo", xp=0, fought=False)]),
        SubnetPlace("Level 1", level()),
        Transition("Enter", moves, inputs=[Arcs.take("hero", "Door")],
                   outputs=[Arcs.output("hero", Port("Level 1", "Lobby"))], waits_for_launch=True),
    ], exposed=True)


def refuses(hero: Hero) -> Hero:
    raise ValueError("the door is stuck")


@petri_net(name="failing-entry", description="A hero's entry into a level fails and waits for its next try")
def failing_entry() -> Net:
    return construct([
        Place("Door", Hero, [Hero(name="Bo", xp=0, fought=False)]),
        SubnetPlace("Level 1", level()),
        Transition("Enter", refuses, inputs=[Arcs.take("hero", "Door")],
                   outputs=[Arcs.output("hero", Port("Level 1", "Lobby"))], inline=True, tries=2),
    ], exposed=True)


# --- slow transition functions on a port, outside and inside --------------------------------------


GATE = {"open": None}  # an asyncio.Event the slow transition functions wait on, set per test


async def slow(hero: Hero) -> Hero:
    await GATE["open"].wait()
    return hero


@petri_net(name="slow-door", description="A hero enters a level slowly")
def slow_door() -> Net:
    return construct([
        Place("Door", Hero, [Hero(name="Ada", xp=0, fought=False)]),
        SubnetPlace("Level", level()),
        Transition(
            "Enter", slow,
            inputs=[Arcs.take("hero", "Door")],
            outputs=[Arcs.output("lobby", Port("Level", "Lobby"))],
        ),
    ])


@petri_net(name="slow-lobby", description="A hero walks slowly out of a level's lobby")
def slow_lobby() -> Net:
    inside = construct([
        Place("Lobby", Hero, [Hero(name="Ada", xp=0, fought=False), Hero(name="Bo", xp=0, fought=False)], port=True),
        Place("Arena", Hero),
        Transition("Walk In", slow, inputs=[Arcs.take("hero", "Lobby")], outputs=[Arcs.output("arena", "Arena")]),
    ], template="Slow Level")
    return construct([Place("Door", Hero), SubnetPlace("Level", inside)])


@petri_net(name="lone-level", description="A level loaded on its own")
def lone_level() -> Net:
    return level()


@petri_net(name="held-levels", description="A hero enters a level and walks in, each transition function held at HELD")
def held_levels() -> Net:
    """The world of ``levels`` cut down to a door and level 1's lobby and arena,
    its transition functions those of this file, which a test can hold in
    flight."""
    inside = construct([
        Place("Lobby", Hero, port=True),
        Place("Arena", Hero),
        Transition("Walk In", moves, inputs=[Arcs.take("hero", "Lobby")], outputs=[Arcs.output("arena", "Arena")]),
    ], template="Held Level")
    return construct([
        Place("Door", Hero, [Hero(name="Ada", xp=0, fought=False)]),
        SubnetPlace("Level 1", inside),
        Transition(
            "Enter", moves,
            inputs=[Arcs.take("hero", "Door")],
            outputs=[Arcs.output("lobby", Port("Level 1", "Lobby"))],
        ),
    ])


@pytest.fixture
def gate():
    GATE["open"] = asyncio.Event()
    yield GATE["open"]
    GATE["open"].set()


@pytest.fixture
def held():
    """``HELD`` open again after the test, whatever became of it."""
    yield HELD
    HELD.set()


# --- the tests ------------------------------------------------------------------------------------


class TestLoadingAndRecords:
    async def test_a_net_with_subnet_places_loads_and_each_subnet_is_known_from_the_load(self):
        h = await loaded(levels, net="levels")
        state = result(await h.send("get_state"))
        entry = state["marking"]["places"]["Level 1"]
        assert set(entry) == {"subnet", "ports"}
        assert entry["subnet"] == {"nested_id": entry["subnet"]["nested_id"], "path": L1, "template": "Level",
                                   "marking_stamp": 0, "count": 1}, "the token of its gate"
        by_id = result(await h.send("get_state", {"nested_id": entry["subnet"]["nested_id"]}))
        by_path = result(await h.send("get_state", {"path": L1}))
        assert by_id == by_path
        assert (by_path["net"], by_path["generation"], by_path["template"], by_path["path"]) == ("Level 1", 1, "Level", L1)
        assert by_path["nested_id"] != state["marking"]["places"]["Level 2"]["subnet"]["nested_id"]

    async def test_a_subnet_has_its_own_progress_and_log_view(self):
        h = await loaded(levels, net="levels")
        for _ in range(4):
            await h.send("fire", {"wait": True})
        inside = result(await h.send("get_state", {"path": L1}))
        once = {"reserved": 1, "launched": 1, "landed": 1, "failed": 0}
        assert {name: each["counts"] for name, each in inside["transitions"].items()} == {
            "Walk In": once, "Fight": once, "Win": once,
        }
        assert inside["progress"]["counts"] == {"reserved": 3, "launched": 3, "landed": 3, "failed": 0}
        assert inside["progress"]["last_landed"] == "Win"
        world = result(await h.send("get_state"))
        assert world["progress"]["counts"] == once, "the world counts its own firings alone"
        assert world["transitions"]["Enter"]["counts"] == once
        entries = result(await h.send("get_log", {"path": L1}))["entries"]
        assert [entry["transition"] for entry in entries] == ["Walk In", "Fight", "Win"]
        assert all(entry["path"] == L1 for entry in entries)

    async def test_a_reset_builds_new_subnets_and_takes_their_baselines_afresh(self):
        h = await loaded(levels, net="levels")
        before = await nested_id(h, L1)
        await h.send("fire", {"wait": True})
        await h.send("reset")
        after = await nested_id(h, L1)
        assert after != before
        assert error(await h.send("get_state", {"nested_id": before})) == "unknown_net"
        lines = await h.send("fire", {"wait": True})
        [(wrapper, enabled)] = inner(lines, "enabled")
        assert wrapper["nested_id"] == after
        assert enabled["transitions"] == {"Walk In": {
            "enabling_degree": 1, "waiting_for_free_token": False, "firable": True, "waiting_for_thread": False,
        }}

    async def test_the_levels_net_is_served_and_runs_to_rest(self):
        """A level's ``reward`` is fixed by its template: no request sets it."""
        h = await loaded(levels, net="levels")
        reward = {"param": "reward", "value": 5}
        assert error(await h.send("set_param", reward)) == "invalid_params", "the world declares no reward"
        assert error(await h.send("set_param", {**reward, "path": L2})) == "invalid_params", "the outer net only"
        lines = await h.send("start")
        assert outer(lines, "execution_stopped")[-1]["reason"] == "no_enabled_transitions"
        state = result(await h.send("get_state"))
        assert state["marking"]["places"]["Outside"]["count"] == 3
        assert [entry["subnet"]["count"] for name, entry in state["marking"]["places"].items() if name.startswith("Level")] == [1, 1]
        assert all(entry["ports"]["Gate"]["count"] == 1 for name, entry in state["marking"]["places"].items()
                   if name.startswith("Level")), "nobody is left inside, and the gates are open"
        outside = result(await h.send("query", {"places": ["Outside"]}))["matches"]
        assert [(m["json"]["name"], m["json"]["xp"]) for m in outside] == [("Ada", 3), ("Bram", 3), ("Cato", 3)]


class TestTopology:
    async def test_the_outer_topology_lists_a_subnet_place_with_its_ports_and_arcs_name_a_port(self):
        h = await loaded(levels, net="levels")
        topology = result(await h.send("get_state"))["topology"]
        assert topology["places"][1] == {
            "name": "Level 1", "type_name": "Level", "subnet": True, "stepping": "take_turns",
            "ports": [{"name": "Lobby", "type_name": "Hero", "serializable": True},
                      {"name": "Exit Hall", "type_name": "Hero", "serializable": True},
                      {"name": "Gate", "type_name": "str", "serializable": True}],
        }
        assert {"name": "hero", "place": "Level 1", "port": "Exit Hall", "transition": "Climb", "direction": "in",
                "does": "take"} in topology["arcs"]
        assert {"name": "hero", "place": "Level 2", "port": "Lobby", "transition": "Climb", "direction": "out",
                "count": 1} in topology["arcs"]
        assert all(place["name"] != "Arena" for place in topology["places"]), "nothing else of the subnet"

    async def test_a_subnets_own_topology_marks_its_ports_and_so_does_a_net_loaded_alone(self):
        h = await loaded(levels, lone_level, net="levels")
        places = result(await h.send("get_state", {"path": L1}))["topology"]["places"]
        assert [place.get("port") for place in places] == [True, None, True, True]
        await h.send("load", {"net": "lone-level"})
        places = result(await h.send("get_state"))["topology"]["places"]
        assert [place.get("port") for place in places] == [True, None, True, True], "every net shows its ports"

    async def test_a_subnet_place_without_a_template_has_an_empty_type_name(self):
        h = await loaded(slow_door, slow_lobby, net="slow-lobby")
        place = result(await h.send("get_state"))["topology"]["places"][1]
        assert place["type_name"] == "Slow Level"
        harness = await loaded(yard_world, net="yard")
        assert result(await harness.send("get_state"))["topology"]["places"][1]["type_name"] == "Runner Yard"

        @petri_net(name="unstamped")
        def unstamped() -> Net:
            return construct([SubnetPlace("Inside", construct([Place("In", int, port=True)]))])

        h = await loaded(unstamped, net="unstamped")
        state = result(await h.send("get_state"))
        assert state["topology"]["places"][0]["type_name"] == ""
        assert "template" not in state["marking"]["places"]["Inside"]["subnet"]


class TestAddresses:
    async def test_a_subnet_step_names_its_subnet_and_the_wrong_steps_name_none(self):
        h = await loaded(levels, net="levels")
        assert result(await h.send("get_state", {"path": L1}))["net"] == "Level 1"
        for path, words in [
            ([{"place": "Door"}], "step 0 of the path: place 'Door' is not a subnet place"),
            ([{"place": "Nowhere"}], "step 0 of the path: no place named 'Nowhere'"),
            ([{"place": "Level 1", "token": "1", "net": ""}], "step 0 of the path: place 'Level 1' is a subnet place"),
            ([{"place": "Level 1"}, {"place": "Lobby"}], "step 1 of the path: place 'Lobby' is not a subnet place"),
        ]:
            lines = await h.send("get_state", {"path": path})
            assert error(lines) == "unknown_net"
            assert lines[-1]["error"]["message"].startswith(words), lines

    async def test_two_depths_of_subnets(self):
        h = await loaded(tower, net="tower", params={"room": "inner_first"})
        room_id = await nested_id(h, ROOM)
        assert result(await h.send("get_state", {"nested_id": room_id}))["path"] == ROOM
        floor_state = result(await h.send("get_state", {"path": FLOOR}))
        assert floor_state["marking"]["places"]["Room"]["subnet"]["path"] == ROOM
        assert floor_state["marking"]["places"]["Room"]["subnet"]["nested_id"] == room_id
        await h.send("fire", {"wait": True})  # Enter
        await h.send("fire", {"wait": True})  # the floor's Go In
        lines = await h.send("fire", {"wait": True})  # the room's Sit, two levels down
        assert fired(lines)["path"] == ROOM and fired(lines)["nested_id"] == room_id
        [(wrapper, launched)] = inner(lines, "launched")
        assert wrapper["path"] == ROOM and launched["transition"] == "Sit"

    async def test_a_subnet_inside_a_tokens_net(self):
        h = await loaded(harbour, net="harbour")
        token = result(await h.send("get_state"))["marking"]["places"]["Harbour"]["tokens"][0]
        [net] = token["nets"]
        hold_path = [{"place": "Harbour", "token": token["id"], "net": ""}, {"place": "Hold"}]
        hold = result(await h.send("get_state", {"path": hold_path}))
        assert (hold["net"], hold["template"], hold["path"]) == ("Hold", "Runner Hold", hold_path)
        ship_state = result(await h.send("get_state", {"nested_id": net["nested_id"]}))
        assert ship_state["marking"]["places"]["Hold"]["subnet"]["path"] == hold_path
        lines = await h.send("fire", {"wait": True})  # the ship's Load, into its hold's bay
        assert fired(lines)["path"] == hold_path[:1]
        [(wrapper, launched)] = inner(lines, "launched")
        [(_, landed)] = inner(lines, "landed")
        assert (landed["produced"][0]["place"], landed["produced"][0]["port"]) == ("Hold", "Bay")
        assert set(landed["subnet_marking_stamps"]) == {"Hold"}
        assert wrapper["marking_stamp"] == result(lines)["marking_stamp"], "the world sees no port of the hold"
        lines = await h.send("fire", {"wait": True})  # the hold's Stow, two levels down
        assert fired(lines)["path"] == hold_path
        [(wrapper, launched)] = inner(lines, "launched")
        assert wrapper["path"] == hold_path and "outer_marking_stamp" in launched

    async def test_a_subnet_dies_with_the_token_whose_net_holds_it(self):
        h = await loaded(harbour, net="harbour")
        token = result(await h.send("get_state"))["marking"]["places"]["Harbour"]["tokens"][0]
        hold_path = [{"place": "Harbour", "token": token["id"], "net": ""}, {"place": "Hold"}]
        hold_id = await nested_id(h, hold_path)
        firings = [fired(await h.send("fire", {"wait": True}))["transition"] for _ in range(3)]
        assert firings == ["Load", "Stow", "Scrap"]
        assert error(await h.send("get_state", {"nested_id": hold_id})) == "unknown_net"
        assert error(await h.send("get_state", {"path": hold_path})) == "unknown_net"

    async def test_a_tokens_net_inside_a_port(self):
        h = await loaded(yard_world, net="yard")
        lines = await h.send("fire", {"wait": True})  # Hire: the worker onto the yard's bench
        assert fired(lines)["transition"] == "Hire"
        [produced] = outer(lines, "landed")[0]["produced"]
        assert (produced["place"], produced["port"]) == ("Yard", "Bench")
        bench = result(await h.send("get_place_tokens", {"place": "Yard", "port": "Bench"}))
        [token] = bench["tokens"]
        worker_path = [{"place": "Yard"}, {"place": "Bench", "token": token["id"], "net": ""}]
        assert token["nets"][0]["path"] == worker_path, "a port's tokens' nets are reached through the subnet"
        lines = await h.send("fire", {"wait": True})  # the worker's Work, in the yard's bench
        assert fired(lines)["path"] == worker_path
        assert inner(lines, "launched")[0][0]["path"] == worker_path
        worker_state = result(await h.send("get_state", {"path": worker_path}))
        once = {"reserved": 1, "launched": 1, "landed": 1, "failed": 0}
        assert worker_state["progress"]["counts"] == worker_state["transitions"]["Work"]["counts"] == once
        through = result(await h.send("get_token", {"id": token["id"], "path": [{"place": "Yard"}]}))
        assert through["nets"][0]["path"] == worker_path


class TestHeartbeat:
    """While a firing flies, the heartbeat counts it and names it as ``longest``, and
    names the inner net it is in by the ``path`` and ``nested_id`` that its ``fire``
    answer carries. Each transition function is held on its thread while the
    heartbeat is read."""

    async def test_a_transition_function_in_a_subnet_and_one_in_the_loaded_net(self, held):
        h = await loaded(held_levels, net="held-levels")
        assert names_no_function(heartbeat(h))
        beat, answer = await held_fire(h)
        assert answer["transition"] == named(beat)["transition"] == "Enter"
        assert named(beat)["launched_at"].endswith("Z") and named(beat)["firing"] == answer["firing"]
        assert "path" not in named(beat) and "nested_id" not in named(beat), "a firing of the loaded net"
        assert "path" not in answer and "nested_id" not in answer
        assert names_no_function(heartbeat(h))
        level_1 = await nested_id(h, L1)
        beat, answer = await held_fire(h)
        assert (named(beat)["transition"], named(beat)["path"], named(beat)["nested_id"]) == ("Walk In", L1, level_1)
        assert (answer["transition"], answer["path"], answer["nested_id"]) == ("Walk In", L1, level_1)
        assert names_no_function(heartbeat(h))

    async def test_a_transition_function_in_a_tokens_net_and_in_a_subnet_inside_it(self, held):
        h = await loaded(harbour, net="harbour")
        token = result(await h.send("get_state"))["marking"]["places"]["Harbour"]["tokens"][0]
        ship_path = [{"place": "Harbour", "token": token["id"], "net": ""}]
        hold_path = ship_path + [{"place": "Hold"}]
        ship_id, hold_id = token["nets"][0]["nested_id"], await nested_id(h, hold_path)
        for transition, path, net_id in [("Load", ship_path, ship_id), ("Stow", hold_path, hold_id)]:
            beat, answer = await held_fire(h)
            assert (named(beat)["transition"], named(beat)["path"], named(beat)["nested_id"]) == (
                transition, path, net_id,
            )
            assert (answer["transition"], answer["path"], answer["nested_id"]) == (transition, path, net_id)
            assert names_no_function(heartbeat(h))
        beat, answer = await held_fire(h)
        assert answer["transition"] == named(beat)["transition"] == "Scrap"
        assert "path" not in named(beat) and "nested_id" not in named(beat), "a firing of the loaded net"
        assert names_no_function(heartbeat(h))

    async def test_a_transition_function_in_a_tokens_net_inside_a_port(self, held):
        h = await loaded(yard_world, net="yard")
        await h.send("fire", {"wait": True})  # Hire: the worker onto the yard's bench
        [token] = result(await h.send("get_place_tokens", {"place": "Yard", "port": "Bench"}))["tokens"]
        worker_path = [{"place": "Yard"}, {"place": "Bench", "token": token["id"], "net": ""}]
        beat, answer = await held_fire(h)
        assert (named(beat)["transition"], named(beat)["path"], named(beat)["nested_id"]) == (
            "Work", worker_path, token["nets"][0]["nested_id"],
        )
        assert (answer["path"], answer["nested_id"]) == (named(beat)["path"], named(beat)["nested_id"])


class TestReferences:
    async def test_a_firing_names_a_port_beside_its_place_and_the_log_by_the_object(self):
        h = await loaded(levels, net="levels")
        enter = await h.send("fire", {"wait": True})
        [launched], [landed] = outer(enter, "launched"), outer(enter, "landed")
        assert launched["tokens"] == [
            {"arc": "hero", "place": "Door", "id": "1", "does": "take"},
            {"arc": "gate", "place": "Level 1", "port": "Gate", "id": "1", "does": "take"},
        ]
        [produced] = landed["produced"]
        assert {key: produced[key] for key in ("arc", "place", "port", "id")} == {
            "arc": "hero", "place": "Level 1", "port": "Lobby", "id": "2",
        }
        for _ in range(11):  # every hero through level 1, for whom Climb waits
            await h.send("fire", {"wait": True})
        climb = await h.send("fire", {"wait": True})
        assert fired(climb)["transition"] == "Climb"
        taken = outer(climb, "launched")[0]["tokens"][0]
        assert (taken["place"], taken["port"]) == ("Level 1", "Exit Hall")
        log = result(await h.send("get_log"))["entries"]
        assert log[0]["produced"][0] == {"arc": "hero", "place": "Level 1", "port": "Lobby", "id": "2"}
        assert {key: log[-1]["consumed"][0][key] for key in ("arc", "place", "port")} == {
            "arc": "hero", "place": "Level 1", "port": "Exit Hall",
        }
        assert "path" not in log[-1], "the world's firing is the world's entry"

    async def test_added_removed_and_a_changed_token_name_a_port(self):
        """``added`` and ``removed`` name a port with ``port`` beside ``place``, and so
        does a firing, which takes a token there and puts a changed one back, with its keys."""
        h = await loaded(keyed_world, net="keyed-world")
        await h.send("switch_off", {"transition": "Promote"})
        await h.send("fire", {"wait": True})
        await h.send("fire", {"wait": True})
        await h.send("switch_off", {"transition": "Enter"})
        await h.send("switch_on", {"transition": "Promote"})
        lines = await h.send("fire", {"wait": True})  # Promote: Ada, at the front of the lobby, comes back a lord
        lobby = {"place": "Level", "port": "Lobby"}
        [launched], [landed] = outer(lines, "launched"), outer(lines, "landed")
        assert launched["tokens"][1] == {"arc": "knight", **lobby, "id": "1", "does": "take"}
        [produced] = landed["produced"]
        assert {key: produced[key] for key in ("arc", "place", "port", "id", "keys")} == {
            "arc": "knight", **lobby, "id": "3", "keys": {"name": "Ada", "role": "Lord"},
        }, "a new token, under a new id"
        assert set(launched["subnet_marking_stamps"]) == set(landed["subnet_marking_stamps"]) == {"Level"}
        now = result(await h.send("get_place_tokens", lobby))["tokens"]
        assert [(t["id"], t["keys"]["name"]) for t in now] == [("2", "Bo"), ("3", "Ada")], "the newest in the lobby"
        lines = await h.send("press", {"control": "clear"})
        removed = outer(lines, "removed")
        assert [(r["place"], r["port"]) for r in removed] == [("Level", "Lobby")] * 2
        lines = await h.send("press", {"control": "release", "value": "Cy"})
        [added] = outer(lines, "added")
        assert (added["place"], added["port"], added["keys"]) == ("Level", "Exit Hall", {"name": "Cy", "role": "Bard"})

    async def test_hidden_names_a_port_under_its_subnets_filter(self):
        h = await loaded(keyed_world, net="keyed-world")
        mages = {"function": "equal", "key": "role", "value": "Mage"}
        await h.send("set_filter", {"filter": mages, "path": [{"place": "Level"}]})
        lines = await h.send("press", {"control": "admit", "value": "Ada"})
        [hidden] = outer(lines, "hidden")
        assert (hidden["kind"], hidden["place"], hidden["port"]) == ("added", "Level", "Lobby")
        assert set(hidden["subnet_marking_stamps"]) == {"Level"}
        lines = await h.send("press", {"control": "admit", "value": "Bo"})
        assert outer(lines, "added")[0]["port"] == "Lobby"


class TestState:
    async def test_a_subnet_places_entry_holds_its_subnet_and_its_ports_under_the_token_limit(self):
        h = await loaded(levels_eve, net="levels-eve")
        entry = result(await h.send("get_state", {"token_limit": 2}))["marking"]["places"]["Level 2"]
        assert entry["subnet"]["count"] == 4, "its ports included, and its own places"
        assert entry["ports"]["Lobby"]["count"] == 3 and len(entry["ports"]["Lobby"]["tokens"]) == 2
        assert entry["ports"]["Exit Hall"] == {"count": 0, "tokens": []}

    async def test_a_port_is_projected_by_its_subnets_filter_in_both_views(self):
        h = await loaded(keyed_world, net="keyed-world")
        await h.send("fire", {"wait": True})
        await h.send("fire", {"wait": True})
        mages = {"function": "equal", "key": "role", "value": "Mage"}
        await h.send("set_filter", {"filter": mages, "path": [{"place": "Level"}]})
        lobby = result(await h.send("get_state"))["marking"]["places"]["Level"]["ports"]["Lobby"]
        assert (lobby["count"], lobby["matching"], [t["keys"]["name"] for t in lobby["tokens"]]) == (2, 1, ["Bo"])
        assert "matching" not in result(await h.send("get_state"))["marking"]["places"]["Door"]
        inside = result(await h.send("get_state", {"path": [{"place": "Level"}]}))["marking"]["places"]["Lobby"]
        assert (inside["count"], inside["matching"]) == (2, 1)
        found = result(await h.send("query"))["matches"]
        assert [(m["place"], m.get("port"), m["token"]["id"]) for m in found] == [
            ("Ticks", None, "3"), ("Level", "Lobby", lobby["tokens"][0]["id"]),
        ], "the world's own places by its own filter, none; the port by its subnet's"
        everyone = result(await h.send("query", {"prefix": ""}))["matches"]
        assert [(m["place"], m.get("port")) for m in everyone] == [
            ("Ticks", None), ("Level", "Lobby"), ("Level", "Lobby"),
        ], "a filter of its own, ports included"


class TestRequests:
    async def test_a_ports_tokens_are_read_and_put_both_ways_with_the_subnets_ids(self):
        """The world's own ``Enter`` puts a hero into level 1's lobby by the pair, and an
        inject by path, at the subnet, puts another, the world being declared exposed. The
        encapsulated world refuses both injects (``encapsulated_net``): by the pair since it marks
        no port (``tests/test_runner_encapsulated_nets.py``), and by path since it shields
        its levels."""
        encapsulated = await loaded(levels, net="levels")
        hero = {"name": "Cato", "xp": 0, "fought": False}
        assert error(await encapsulated.send("inject", {"place": "Level 1", "port": "Lobby", "token": hero})) == "encapsulated_net"
        assert error(await encapsulated.send("inject", {"place": "Lobby", "path": L1, "token": hero})) == "encapsulated_net"
        h = await loaded(exposed_levels, net="exposed-levels")
        await h.send("fire", {"wait": True})  # Enter: Ada, through the pair
        [ada] = result(await h.send("get_place_tokens", {"place": "Lobby", "path": L1}))["tokens"]
        by_place = result(await h.send("inject", {"place": "Lobby", "path": L1, "token": hero}))
        cato = str(int(ada["id"]) + 1)
        assert by_place["id"] == cato and by_place["path"] == L1, "one counter, the subnet's"
        outside = result(await h.send("get_place_tokens", {"place": "Level 1", "port": "Lobby"}))
        inside = result(await h.send("get_place_tokens", {"place": "Lobby", "path": L1}))
        assert outside["tokens"] == inside["tokens"] and [t["id"] for t in inside["tokens"]] == [ada["id"], cato]
        assert (outside["place"], outside["port"]) == ("Level 1", "Lobby") and "port" not in inside
        # Each answered with the stamp of the net it addressed.
        assert outside["marking_stamp"] == result(await h.send("get_state"))["marking_stamp"]
        assert inside["marking_stamp"] == result(await h.send("get_state", {"path": L1}))["marking_stamp"]

    async def test_a_ports_token_is_read_through_its_subnet(self):
        h = await loaded(levels, net="levels")
        await h.send("fire", {"wait": True})  # Enter: Ada, the world's token 1, is the level's token 2 now
        assert error(await h.send("get_token", {"id": "1"})) == "unknown_token"
        value = result(await h.send("get_token", {"id": "2", "path": L1}))
        assert (value["place"], value["kind"], value["value"]) == ("Lobby", "json", {"name": "Ada", "xp": 0, "fought": False})

    async def test_the_errors_of_naming_a_port(self):
        h = await loaded(levels, net="levels")
        hero = {"name": "Bram", "xp": 0, "fought": False}
        for method, params, code in [
            ("get_place_tokens", {"place": "Level 1"}, "invalid_params"),
            ("inject", {"place": "Level 1", "token": hero}, "invalid_params"),
            ("get_place_tokens", {"place": "Level 1", "port": "Arena"}, "unknown_place"),
            ("get_place_tokens", {"place": "Level 1", "port": "Kitchen"}, "unknown_place"),
            ("inject", {"place": "Door", "port": "Lobby", "token": hero}, "unknown_place"),
            ("get_place_tokens", {"place": "Nowhere", "port": "Lobby"}, "unknown_place"),
            ("get_place_tokens", {"place": "Level 1", "port": 3}, "invalid_params"),
            ("get_place_tokens", {"place": "Level 1", "port": "Lobby", "path": L1}, "unknown_place"),
            ("inject", {"place": "Level 1", "port": "Lobby", "token": {"name": "Bram"}}, "invalid_token"),
        ]:
            assert error(await h.send(method, params)) == code, (method, params)

    async def test_filters_and_distinct_name_a_port_by_the_object(self):
        h = await loaded(keyed_world, net="keyed-world")
        await h.send("fire", {"wait": True})
        lobby = {"place": "Level", "port": "Lobby"}
        found = result(await h.send("query", {"places": [lobby]}))["matches"]
        assert [(m["place"], m["port"]) for m in found] == [("Level", "Lobby")]
        assert result(await h.send("query", {"places": ["Level"]}))["count"] == 0, "it holds none"
        found = result(await h.send("query", {"prefix": "Lob"}))["matches"]
        assert [m.get("port") for m in found] == ["Lobby"], "a port by its own name"
        assert result(await h.send("distinct", {"key": "name", "places": [lobby]}))["values"] == ["Ada"]
        assert result(await h.send("distinct", {"key": "name"}))["values"] == ["Bo", "Ada"]
        await h.send("set_filter", {"places": [lobby, "Door"]})
        for bad, code in [
            ({"places": [{"place": "Level", "port": "Kitchen"}]}, "unknown_place"),
            ({"places": [{"place": "Door", "port": "Lobby"}]}, "unknown_place"),
            ({"places": [{"place": "Level"}]}, "invalid_params"),
            ({"places": [{"place": "Level", "port": 7}]}, "invalid_params"),
            ({"places": "Level"}, "invalid_params"),
        ]:
            assert error(await h.send("query", bad)) == code, bad
        other_keys = {"places": [{"place": "Level", "port": "Lobby", "note": "ignored"}]}
        assert result(await h.send("query", other_keys))["count"] == 1, "other keys ignored (§2)"
        assert error(await h.send("distinct", {"key": "name", "places": [{"place": 1, "port": "x"}]})) == "invalid_params"


class TestAHeldLevel:
    async def test_a_change_into_a_level_a_reservation_on_its_port_holds_is_refused_held_by_firing(self):
        """While a firing of the world on a port of ``Level 1`` is reserved, the level
        is held still: an inject into it, by path or at the port through the world, a
        launch and a cancel there are refused ``held_by_firing``, nothing changed, and
        a read is answered; each goes once the firing has landed."""
        h = await loaded(booked_level, net="booked-level")
        await h.send("fire", {"transition": "Enter"})
        cy = {"name": "Cy", "xp": 0, "fought": False}
        held = "is held still while firing 1 of transition 'Enter', which has an arc on one of its ports, is reserved"
        for method, params in [
            ("inject", {"place": "Lobby", "path": L1, "token": cy}),
            ("inject", {"place": "Level 1", "port": "Lobby", "token": cy}),
            ("launch", {"transition": "Walk In", "path": L1}),
            ("cancel", {"transition": "Walk In", "path": L1}),
        ]:
            lines = await h.send(method, params)
            assert error(lines) == "held_by_firing", (method, params)
            assert held in lines[-1]["error"]["message"]
        lobby = result(await h.send("get_place_tokens", {"place": "Lobby", "path": L1}))
        assert lobby["count"] == 0, "nothing changed, and the read is answered"
        await h.send("launch", {"transition": "Enter", "wait": True})
        assert result(await h.send("inject", {"place": "Lobby", "path": L1, "token": cy}))["status"] == "injected"


    @pytest.mark.parametrize("factory, net, path, state", [
        (slow_door, "slow-door", [{"place": "Level"}], "is in flight"),
        (failing_entry, "failing-entry", L1, "is between tries, until it lands, fails for good or is cancelled"),
    ], ids=["in flight", "between tries"])
    async def test_a_refusal_a_held_level_leads_names_the_firing(self, factory, net, path, state, gate):
        """Named as where the reason follows another (``rules/nets-inside-nets.md`` 5)."""
        h = await loaded(factory, net=net)
        await h.send("fire", {"transition": "Enter"}, land=False)
        lines = await h.send("launch", {"transition": "Walk In", "path": path}, land=False)
        assert error(lines) == "held_by_firing"
        assert lines[-1]["error"]["message"].endswith(
            f"is held still while firing 1 of transition 'Enter', which has an arc on one of its ports, {state}. "
            f"Make the change once that firing has ended."
        )
        for launch in h.pending:  # not followed: a try waits for a clock no one moves
            launch.coroutine.close()


class TestTwoViews:
    async def test_a_change_is_told_once_by_the_net_through_which_it_was_made(self):
        """The world's ``enabled`` tells, besides its own transitions, the threads in
        use in it and every net inside it, so a firing in the level writes one for the
        world, telling the thread the transition function holds and gives back, its
        transitions empty."""
        h = await loaded(levels, net="levels")
        # Enter, told by the world, whose set loses Enter at the launch, the gate being taken.
        # The landing tells the thread given back.
        lines = await h.send("fire", {"wait": True})
        assert sequence(lines) == ["launched", "enabled", "landed", "enabled", "nested:enabled", "result"]
        lines = await h.send("fire", {"wait": True})  # Walk In, told by the level
        assert sequence(lines) == [
            "nested:launched", "enabled", "nested:enabled", "nested:landed", "enabled", "nested:enabled", "result",
        ]
        assert [(params["transitions"], params["threads"]) for params in outer(lines, "enabled")] == [
            ({}, {"limit": THREADS, "in_use": [[1, 1]]}), ({}, {"limit": THREADS, "in_use": []}),
        ], "the world tells only the thread the level's transition function holds"

    async def test_after_a_change_of_a_port_both_nets_enabled_sets_are_compared_the_outer_first(self):
        """The landing of the last ``Enter``, which changes no transition of the world,
        writes an ``enabled`` for it all the same, telling the thread given back, its
        transitions empty."""
        h = await loaded(exposed_levels, net="exposed-levels")  # exposed, so that an inject by path reaches a level
        lines = await h.send("inject", {"place": "Exit Hall", "path": L2, "token": {"name": "Cy", "xp": 0, "fought": True}})
        assert sequence(lines) == ["nested:added", "enabled", "result"], "the level's set did not change"
        assert outer(lines, "enabled")[0]["transitions"] == {
            "Leave": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True,
                      "waiting_for_thread": False},
        }, "Enter was enabled before and stays as it was"
        # A second token at the gate, so that two heroes may be inside. Then Enter, Ada, at level
        # 1's lobby by the pair: the world's set has Enter back once it lands, Bram and Cato
        # waiting, and the level's has Walk In.
        lines = await h.send("inject", {"place": "Gate", "path": L1, "token": "open"})
        assert sequence(lines) == ["nested:added", "result"], "Enter fires once at a time, and was enabled"
        lines = await h.send("fire", {"wait": True})
        assert fired(lines)["transition"] == "Enter"
        assert sequence(lines) == ["launched", "enabled", "landed", "enabled", "nested:enabled", "result"], "both changed"
        assert [params["transitions"] for params in outer(lines, "enabled")] == [
            {"Enter": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False,
                       "waiting_for_thread": False}},
            {"Enter": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True,
                       "waiting_for_thread": False}},
        ]
        # Enter, Cato, the last at the door: the world's set lost Enter at the launch and
        # does not change at the landing, whose ``enabled`` gives back the thread alone;
        # the level's set does change.
        for _ in ("Bram", "Cato"):
            while fired(lines := await h.send("fire", {"wait": True}))["transition"] != "Enter":
                pass
        assert sequence(lines) == ["launched", "enabled", "landed", "enabled", "nested:enabled", "result"]
        assert [(params["transitions"], params["threads"]) for params in outer(lines, "enabled")] == [
            ({"Enter": {"enabling_degree": 0, "waiting_for_free_token": False, "firable": False,
                        "waiting_for_thread": False}}, {"limit": THREADS, "in_use": [[1, 1]]}),
            ({}, {"limit": THREADS, "in_use": []}),
        ]
        lines = await h.send("inject", {"place": "Lobby", "path": L2, "token": {"name": "Di", "xp": 0, "fought": False}})
        assert sequence(lines) == ["nested:added", "nested:enabled", "result"], "the world's set did not change"

    async def test_a_nets_enabled_precedes_the_nets_inside_it_at_two_depths(self):
        h = await loaded(tower, net="tower", params={"room": "inner_first"})
        await h.send("fire", {"wait": True})  # Enter
        lines = await h.send("fire", {"wait": True})  # the floor's Go In, into the room's den
        enabled_lines = inner(lines, "enabled")
        assert [wrapper["path"] for wrapper, _ in enabled_lines] == [FLOOR, ROOM]


class TestStamps:
    async def test_told_by_the_outer_net_the_subnets_stamp_rides_along_and_it_goes_on_from_there(self):
        h = await loaded(levels, net="levels")
        level_before = result(await h.send("get_state", {"path": L1}))["marking_stamp"]
        lines = await h.send("fire", {"wait": True})  # Enter, into level 1's lobby
        [landed] = outer(lines, "landed")
        assert outer(lines, "launched")[0]["subnet_marking_stamps"] == {"Level 1": level_before + 1}, "the gate's token taken"
        assert landed["subnet_marking_stamps"] == {"Level 1": level_before + 2}
        [(_, enabled)] = inner(lines, "enabled")
        assert enabled["marking_stamp"] == level_before + 2, "the level's own lines carry on from it"
        lines = await h.send("fire", {"wait": True})  # Walk In, told by the level
        [(_, launched)] = inner(lines, "launched")
        assert launched["marking_stamp"] == level_before + 3, "no stamp of the level skipped"

    async def test_told_by_the_subnet_the_outer_stamp_rides_along_and_on_the_wrapper(self):
        h = await loaded(levels, net="levels")
        await h.send("fire", {"wait": True})  # Enter
        world_before = result(await h.send("get_state"))["marking_stamp"]
        lines = await h.send("fire", {"wait": True})  # Walk In, out of the lobby
        [(wrapper, launched)] = inner(lines, "launched")
        assert launched["outer_marking_stamp"] == world_before + 1 == wrapper["marking_stamp"]
        [(wrapper, landed)] = inner(lines, "landed")
        assert "outer_marking_stamp" not in landed and wrapper["marking_stamp"] == world_before + 1
        assert result(await h.send("get_state"))["marking_stamp"] == world_before + 1

    async def test_a_subnets_entry_and_a_token_read_in_it_carry_its_stamp(self):
        """§12.7, §6.5: ``subnet`` says the ``marking_stamp`` the subnet's own state says, at
        any depth, and ``get_token`` that of the subnet it was addressed to."""
        h = await loaded(tower, net="tower")
        for _ in range(3):  # Enter, the floor's Go In, which moves the room too, and Enter again
            await h.send("fire", {"wait": True})
        world, floor, room = [result(await h.send("get_state", {"path": path})) for path in ([], FLOOR, ROOM)]
        assert world["marking"]["places"]["Floor"]["subnet"]["marking_stamp"] == floor["marking_stamp"]
        assert floor["marking"]["places"]["Room"]["subnet"]["marking_stamp"] == room["marking_stamp"]
        assert len({world["marking_stamp"], floor["marking_stamp"], room["marking_stamp"], 0}) == 4, "each its own"
        [bo] = floor["marking"]["places"]["Lobby"]["tokens"]
        read = result(await h.send("get_token", {"id": bo["id"], "path": FLOOR}))
        assert read["marking_stamp"] == floor["marking_stamp"]

    async def test_one_notification_may_carry_both_fields(self):
        h = await loaded(tower, net="tower")  # the room passive: its den keeps what it is given
        await h.send("fire", {"wait": True})  # Enter Ada
        lines = await h.send("fire", {"wait": True})  # the floor's Go In: out of its lobby, into the room's den
        [(_, launched)] = inner(lines, "launched")
        [(_, landed)] = inner(lines, "landed")
        assert set(launched) >= {"outer_marking_stamp"} and "subnet_marking_stamps" not in launched
        assert set(landed["subnet_marking_stamps"]) == {"Room"} and "outer_marking_stamp" not in landed
        await h.send("fire", {"wait": True})  # Enter Bo
        lines = await h.send("fire", {"wait": True})  # the floor's Gather: from its lobby and from the room's den at once
        [(wrapper, launched)] = inner(lines, "launched")
        assert launched["transition"] == "Gather"
        assert set(launched["subnet_marking_stamps"]) == {"Room"} and "outer_marking_stamp" in launched
        assert wrapper["marking_stamp"] == launched["outer_marking_stamp"], "the world is the floor's outer net"
        room_state = result(await h.send("get_state", {"path": ROOM}))
        assert room_state["marking_stamp"] == launched["subnet_marking_stamps"]["Room"]

    async def test_deeper_down_the_wrapper_carries_the_loaded_nets_stamp_unchanged(self):
        h = await loaded(tower, net="tower", params={"room": "inner_first"})
        await h.send("fire", {"wait": True})  # Enter
        await h.send("fire", {"wait": True})  # Go In
        world = result(await h.send("get_state"))["marking_stamp"]
        floor_stamp = result(await h.send("get_state", {"path": FLOOR}))["marking_stamp"]
        lines = await h.send("fire", {"wait": True})  # the room's Sit, out of its den, which the floor sees
        [(wrapper, launched)] = inner(lines, "launched")
        assert launched["outer_marking_stamp"] == floor_stamp + 1
        assert wrapper["marking_stamp"] == world, "the world does not see the den"
        assert result(await h.send("get_state", {"path": FLOOR}))["marking_stamp"] == floor_stamp + 1

    async def test_a_reader_that_follows_one_net_sees_a_change_told_by_the_other_as_a_gap(self):
        h = await loaded(exposed_levels, net="exposed-levels")  # exposed, so that an inject by path reaches a level
        world_lines, level_lines = [], []
        level_id = await nested_id(h, L1)
        sends = [("fire", {"wait": True})] * 5  # Enter, Walk In, Fight, Win, Enter again; then one told by the level
        sends.append(("inject", {"place": "Lobby", "path": L1, "token": {"name": "Bram", "xp": 0, "fought": False}}))
        for method, params in sends:
            for line in await h.send(method, params):
                if line.get("method") == "nested" and line["params"]["nested_id"] == level_id:
                    level_lines.append(line["params"]["event"]["params"])
                elif "method" in line and line["method"] != "nested":
                    world_lines.append(line["params"])

        def steps(told):
            stamps = [params["marking_stamp"] for params in told if "transitions" not in params]
            return [after - before for before, after in zip(stamps, stamps[1:])]

        # Walk In and Win moved the world, told by the level; each Enter the level,
        # told by the world: each reader meets the next value more than one on.
        assert steps(world_lines) == [1, 3, 1]
        assert max(steps(level_lines)) > 1

    async def test_a_reader_that_follows_both_nets_sees_no_stamp_skipped_in_either(self):
        held = {"world": 0, "level": 0}
        h2 = await loaded(levels, net="levels")
        level_id = await nested_id(h2, L1)
        for _ in range(5):
            for line in await h2.send("fire", {"wait": True}):
                if line.get("method") == "nested" and line["params"]["nested_id"] == level_id:
                    event = line["params"]["event"]
                    if event["method"] != "enabled":
                        assert event["params"]["marking_stamp"] == held["level"] + 1
                        held["level"] = event["params"]["marking_stamp"]
                    if "outer_marking_stamp" in event["params"]:
                        assert event["params"]["outer_marking_stamp"] == held["world"] + 1
                        held["world"] = event["params"]["outer_marking_stamp"]
                elif line.get("method") in ("launched", "landed", "added", "removed", "hidden"):
                    assert line["params"]["marking_stamp"] == held["world"] + 1
                    held["world"] = line["params"]["marking_stamp"]
                    if "Level 1" in line["params"].get("subnet_marking_stamps", {}):
                        assert line["params"]["subnet_marking_stamps"]["Level 1"] == held["level"] + 1
                        held["level"] = line["params"]["subnet_marking_stamps"]["Level 1"]
        assert held["world"] == result(await h2.send("get_state"))["marking_stamp"]
        assert held["level"] == result(await h2.send("get_state", {"path": L1}))["marking_stamp"]


class TestReadsDuringAFiring:
    async def test_a_subnet_is_read_at_once_while_an_outer_firing_on_its_port_is_in_flight(self, gate):
        """A subnet reached through a port is never held: a read of it is answered at
        once, as the marking stands, and says no firing holds it."""
        h = await loaded(slow_door, net="slow-door")
        lines = await h.send("fire", land=False)
        assert outer(lines, "launched")[0]["tokens"] == [{"arc": "hero", "place": "Door", "id": "1", "does": "take"}]
        assert lines[-1] == {"id": "2", "result": {"firings": [{"firing": 1, "transition": "Enter"}],
                                                   "marking_stamp": 1, "running": False, "running_stamp": 0}}, "answered at launch"
        level = result(await h.send("get_state", {"path": [{"place": "Level"}]}))
        assert level["marking"]["places"]["Lobby"]["count"] == 0 and "held_by" not in level, "answered at once"
        state = result(await h.send("get_state"))
        assert [entry["firing"] for entry in state["transitions"]["Enter"]["in_flight"]] == [1]
        assert state["marking"]["places"]["Door"]["count"] == 0
        assert state["marking"]["places"]["Level"]["ports"]["Lobby"]["count"] == 0
        gate.set()
        await h.land()
        after = result(await h.send("get_state", {"path": [{"place": "Level"}]}))
        assert after["marking"]["places"]["Lobby"]["count"] == 1

    async def test_the_outer_net_reads_a_port_as_a_firing_of_the_subnet_leaves_it(self, gate):
        h = await loaded(slow_lobby, net="slow-lobby")
        lines = await h.send("fire", {"wait": True}, land=False)  # the level's Walk In, out of its own lobby
        assert sequence(lines) == ["nested:launched", "nested:enabled"], "answered as the firing ends"
        [(wrapper, launched)] = inner(lines, "launched")
        state = result(await h.send("get_state"))
        assert state["marking_stamp"] == launched["outer_marking_stamp"] == wrapper["marking_stamp"]
        lobby = state["marking"]["places"]["Level"]["ports"]["Lobby"]
        assert lobby["count"] == 1 and [t["id"] for t in lobby["tokens"]] == ["2"], "Ada is out, Bo waits"
        assert state["marking"]["places"]["Level"]["subnet"]["count"] == 1
        page = result(await h.send("get_place_tokens", {"place": "Level", "port": "Lobby"}))
        assert page["count"] == 1 and page["marking_stamp"] == state["marking_stamp"]
        gate.set()
        answer = fired(await h.land())
        assert (answer["transition"], answer["path"], answer["status"]) == ("Walk In", [{"place": "Level"}], "landed")
        after = result(await h.send("get_state"))["marking"]["places"]["Level"]
        assert after["ports"]["Lobby"]["count"] == 1 and after["subnet"]["count"] == 2


class TestSavedForms:
    async def test_a_token_whose_net_holds_a_subnet_place_has_its_subnet_as_a_list_of_one(self):
        h = await loaded(harbour, net="harbour")
        token = result(await h.send("get_state"))["marking"]["places"]["Harbour"]["tokens"][0]
        value = result(await h.send("get_token", {"id": token["id"]}))
        assert value["kind"] == "json"
        assert value["value"]["template"] == "Runner Ship"
        [hold_form] = value["value"]["marking"]["Hold"]
        assert hold_form == {"template": "Runner Hold", "marking": {"Bay": [], "Deep": []}, "params": {},
                             "switched_on": {"Stow": True}, "stepping": {}, "counts": {}, "highest_firing": 0}
        hold_form["marking"]["Bay"] = ["barrel"]
        lines = await h.send("inject", {"place": "Harbour", "token": value["value"]})
        new = result(lines)["id"]
        hold_path = [{"place": "Harbour", "token": new, "net": ""}, {"place": "Hold"}]
        bay = result(await h.send("get_place_tokens", {"place": "Bay", "path": hold_path}))
        assert [t["label"] for t in bay["tokens"]] == ["'barrel'"]
        ship_path = hold_path[:1]
        outside = result(await h.send("get_place_tokens", {"place": "Hold", "port": "Bay", "path": ship_path}))
        assert outside["tokens"] == bay["tokens"]
