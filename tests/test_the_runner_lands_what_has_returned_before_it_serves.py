"""Where a transition function has returned and the runner has not yet handled that, it
lands what has returned before it serves the input that comes next, a request of any
kind or a run's next turn, as if the wake had come first (PROTOCOL.md §6.3): what has
returned is told, each key asked, the answers it completes written, a running net stopped on
what failed, and only then is the request served, on the net as that left it.

Each case runs twice, the wake first and the request first, and the lines and the keys
asked are the same. Every function is held by an event a test sets; nothing waits by time."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import Arcs, ControlSpec, ManualTime, Net, NetOperations, Place, Timings, Transition, petri_net
from petritype.core.keys import Key
from petritype.runner.owner import METHODS
from tests.test_runner_owner import Harness, methods

pytestmark = pytest.mark.asyncio

NINE = datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
STILL = {"kind": "simulated", "start": "2026-12-23T09:00:00.000Z"}
MOVING = {**STILL, "rate": 1}


class Yard:
    """The runner on a net whose two bays are each keyed by what they hold: each question is
    in ``asked``, as the bay's number, its crates and those loaded, and the key of a bay in
    ``fails`` raises. In a bay ``Load``, async, returns once the bay's gate is open, raising
    where it ``breaks``, and ``Pack`` is inline; both are reserved. ``Ring`` and ``Wrap`` of the net
    around, ``Wrap`` reserved, change no bay. Request 2, a ``launch`` with ``wait``, waits for the first
    bay's ``Load``, and where no request does the program launched it; the second's runs on."""

    def __init__(self, *, clock: dict, breaks: bool) -> None:
        self.asked: list[tuple[int, tuple, tuple]] = []
        self.fails: set[int] = set()
        self.nets: list[Net] = []
        self.gates = [asyncio.Event(), asyncio.Event()]
        self.clock = clock

        def held(bay: Net) -> int:
            crates, loaded = (tuple(bay.place_named(name).tokens) for name in ("Crates", "Loaded"))
            for number in (at for at, each in enumerate(self.nets, start=1) if each is bay):
                self.asked.append((number, crates, loaded))
                if number in self.fails:
                    raise RuntimeError("the scale broke")
            return len(crates)

        def bay(gate: asyncio.Event) -> Net:
            async def load(crate: int) -> int:
                await gate.wait()
                if breaks:
                    raise ValueError("the crane broke")
                return crate

            def moves(name: str, function, **more) -> Transition:
                return Transition(name, function, inputs=[Arcs.take("crate", "Crates")],
                                  outputs=[Arcs.output("out", "Loaded")], waits_for_launch=True, **more)

            return NetOperations.build([
                Place("Crates", int, [1, 2, 3]), Place("Loaded", int),
                moves("Load", load), moves("Pack", lambda crate: crate, inline=True),
            ], exposed=True)

        def bell(name: str, **more) -> Transition:
            return Transition(name, lambda bell: None, inputs=[Arcs.take("bell", "Bells")], inline=True, **more)

        @petri_net(name="yard", controls={"ring": ControlSpec.fire("Ring", "Ring")})
        def yard(volume: int = 3) -> Net:
            return NetOperations.build([
                Place("Bays", Net, [bay(gate) for gate in self.gates], nested=True, stepping="passive",
                      keys={"crates": Key(held, kind=int)}),
                Place("Bells", int, [1, 2, 3, 4]), bell("Ring"), bell("Wrap", waits_for_launch=True),
            ], params={"volume": volume}, exposed=True)

        self.time = ManualTime(NINE)
        self.h = Harness(yard, real_time=self.time)

    @staticmethod
    async def returned(
        *, waited_for: bool = True, runs: bool = False, breaks: bool = False, fails: bool = False,
        rings: bool = False, until: Optional[str] = None,
    ) -> "Yard":
        """The first bay's ``Load`` has returned, nothing having landed it, and the second's
        is in flight, so that a net that ``runs`` waits for it; or, where it ``rings``, has
        fired ``Ring``, its next turn handed out. Given ``until``, ten seconds on, the clock
        moves, and has passed it by then. The bay's key ``fails`` from here on."""
        yard = Yard(clock=STILL if until is None else MOVING, breaks=breaks)
        await yard.h.send("load", {"net": "yard", "threads": 4, "clock": yard.clock}, land=False)
        net = yard.net
        await NetOperations.fire(net, "Wrap")
        yard.nets = list(net.place_named("Bays").tokens)
        for bay in yard.nets:
            await NetOperations.fire(bay, "Load")
            await NetOperations.fire(bay, "Pack")
        if waited_for:
            await yard.h.send("launch", {"transition": "Load", "wait": True, **yard.at(1)}, land=False)
        else:
            await NetOperations.launch(yard.nets[0], "Load")
        await NetOperations.launch(yard.nets[1], "Load")
        if runs:
            if not rings:
                NetOperations.switch_off(net, "Ring")
            await yard.h.send("start", {} if until is None else {"until": until}, land=False)
        else:
            await yard.h.send("switch_on", {"transition": "Wrap"}, land=False)  # which tells what the program did
        if until is not None:
            yard.time.move_on(11 * SECOND)
        await yard.opens(1)
        if fails:
            yard.fails.add(1)
        yard.asked.clear()
        return yard

    @property
    def net(self) -> Net:
        loaded = self.h.owner._loaded
        assert loaded is not None
        return loaded.outer.net

    async def opens(self, bay: int) -> None:
        """The gate of ``bay`` opens and its ``Load`` returns."""
        self.gates[bay - 1].set()
        [task] = [flight.task for flight in self.nets[bay - 1]._live.values() if flight.task is not None]
        await asyncio.wait([task])

    def at(self, bay: int) -> dict:
        return {"nested_id": str(self.nets[bay - 1].net_id)}

    async def wakes(self) -> list[dict]:
        """The lines of the wake handed out last, those before it having been ended."""
        *ended, last = [await each.coroutine for each in self.h.pending]
        self.h.pending = []
        for landing in ended:
            assert (await self.h.owner.completed(landing)).lines == []
        return await self.h._follow(await self.h.owner.completed(last), False)

    def said(self, lines: list[dict]) -> list[dict]:
        """``lines`` with the time a function took masked, and each nested id, which a process
        counts, as the first bay's id and what is added to it."""
        def masked(key: str, value: Any) -> Any:
            if isinstance(value, dict):
                return {each: masked(each, inside) for each, inside in value.items()}
            if isinstance(value, list):
                return [masked(key, each) for each in value]
            if key == "nested_id" and value is not None:
                return int(value) - self.nets[0].net_id
            return "ms" if key == "duration_ms" else value

        return [masked("", line) for line in lines]

    def close(self) -> None:
        for launch in self.h.pending:
            launch.coroutine.close()
        for returning in self.h.returning:
            returning.close()


def words(lines: list[dict]) -> list[str]:
    """Each line in a word or two: a notification's method, one inside a bay's own after
    ``nested``, an answer's id."""
    return [
        f"nested {line['params']['event']['method']}" if line.get("method") == "nested"
        else line.get("method") or f"answer {line['id']}" for line in lines
    ]


async def either_way(method: str, params: Any, **scene: Any) -> list[dict]:
    """The lines of the request on a net a function has returned in (``Yard.returned``), the
    same lines and the same questions of the keys as where the wake comes before it."""
    ways = []
    for wakes_first in (False, True):
        yard = await Yard.returned(**scene)
        asks = {**params, **({"nested_id": yard.at(params["nested_id"])["nested_id"]} if "nested_id" in params else {})}
        woken = await yard.wakes() if wakes_first else []
        lines = [*woken, *await yard.h.send(method, asks, land=False)]
        assert wakes_first is (words(woken)[:1] in (["nested landed"], ["nested failed"]))
        ways.append((yard.said(lines), yard.asked, yard.h.owner.running_stamp))
        yard.close()
    assert ways[0] == ways[1]
    return ways[0][0]


# One request of each kind, in the words of its answer: whether it is refused.
REQUESTS: list[tuple[str, dict, bool]] = [
    ("describe", {}, False), ("get_state", {}, False), ("get_place_tokens", {"place": "Bays"}, False),
    ("get_token", {"id": "1"}, False), ("get_log", {}, False), ("query", {}, False),
    ("distinct", {"key": "crates"}, False), ("set_filter", {"places": ["Bays"]}, False),
    ("load", {"net": "yard"}, False), ("load", {"net": "yrad"}, True), ("reset", {}, False), ("start", {}, False),
    ("stop", {}, False),
    ("fire", {"transition": "Wrap"}, True), ("step", {}, False), ("launch", {"transition": "Wrap"}, False),
    ("launch", {"transition": "Pack", "nested_id": 1}, False), ("launch", {"transition": "Pack", "nested_id": 2}, False),
    ("cancel", {"transition": "Wrap"}, False), ("cancel", {"transition": "Pack", "nested_id": 1}, False),
    ("press", {"control": "ring"}, False), ("press", {"control": "wring"}, True),
    ("inject", {"place": "Bells", "token": 5}, False), ("inject", {"place": "Crates", "token": 9, "nested_id": 1}, False),
    ("switch_on", {"transition": "Ring"}, False), ("switch_off", {"transition": "Wrap"}, False),
    ("set_param", {"param": "volume", "value": 7}, False),
    ("advance", {"by": 5}, False), ("set_clock_rate", {"rate": 0}, False),
    ("remove_amount", {"place": "Bells", "amount": 1}, True), ("set_amount", {"place": "Bells", "amount": 1}, True),
    ("shutdown", {}, False), ("whistle", {}, True),
]
NAMED = [f"{method} {' '.join(str(each) for each in params.values())}".strip() for method, params, _refused in REQUESTS]
SCENES = {
    "at rest": {}, "running": {"runs": True}, "running and Load failed": {"runs": True, "breaks": True},
    "at rest and the key fails": {"fails": True}, "running and the key fails": {"runs": True, "fails": True},
    "at rest and the key fails and none waits": {"fails": True, "waited_for": False},
    "running and the key fails and none waits": {"runs": True, "fails": True, "waited_for": False},
}


async def test_every_method_is_asked_here():
    assert METHODS <= {method for method, _params, _refused in REQUESTS}


@pytest.mark.parametrize("scene", SCENES.values(), ids=SCENES)
@pytest.mark.parametrize("method, params, refused", REQUESTS, ids=NAMED)
async def test_a_request_of_any_kind_is_served_after_the_landing_as_where_the_wake_came_first(
    method, params, refused, scene,
):
    lines = await either_way(method, params, **scene)
    order = words(lines)
    waited, fails = scene.get("waited_for", True), scene.get("fails", False)
    failed = scene.get("breaks", False)
    own = [each for each in order if each.startswith("answer")][-1]
    served = order.index(own)
    if not scene:
        assert ("error" in lines[served]) is refused
    assert order[0] == ("nested failed" if failed else "nested landed")
    if waited:
        assert order.index("answer 2") < served
        told = lines[order.index("answer 2")]
        assert ("error" in told) is fails and (not fails or told["error"]["code"] == "key_failed")
    told_apart = fails and not waited and not scene.get("runs")
    if told_apart:
        assert order.index("key_failed") < served
    if method not in ("load", "reset"):  # which tell the key once more as they cancel ``Pack``
        assert order.count("key_failed") == told_apart
    stops = bool(scene.get("runs")) and (fails or failed)
    assert order.count("execution_stopped") == (stops and 1)
    if stops:
        stopped = order.index("execution_stopped")
        assert (not waited or order.index("answer 2") < stopped) and stopped < served
        assert lines[stopped]["params"]["reason"] == ("key_failed" if fails else "transition_failed")


def questions(yard: Yard, bay: int = 1) -> list[tuple]:
    """What the key of ``bay`` was asked of, in order: its crates and those loaded."""
    return [(crates, loaded) for number, crates, loaded in yard.asked if number == bay]


@pytest.mark.counts_calls
@pytest.mark.parametrize("method, params, left", [
    ("inject", {"place": "Crates", "token": 9}, ((3, 9), (1,))),
    ("launch", {"transition": "Pack"}, ((3,), (1, 2))),
    ("cancel", {"transition": "Pack"}, ((2, 3), (1,))),
], ids=["an inject", "a launch", "a cancel"])
async def test_a_key_is_asked_after_the_landing_and_again_as_the_request_that_changes_its_net_ends(method, params, left):
    """``Load`` has the first crate and ``Pack`` the second."""
    yard = await Yard.returned()
    lines = await yard.h.send(method, {**params, **yard.at(1)}, land=False)
    assert "result" in lines[-1]
    assert questions(yard) == [((3,), (1,)), left], "each time of another state"
    assert questions(yard, 2) == []
    yard.close()


@pytest.mark.counts_calls
@pytest.mark.parametrize("method, params", [("get_state", {}), ("fire", {"transition": "Ring"}), ("stop", {})])
async def test_a_request_that_leaves_the_landed_net_as_it_is_asks_no_key_again(method, params):
    yard = await Yard.returned()
    await yard.h.send(method, params, land=False)
    assert questions(yard) == [((3,), (1,))]
    yard.close()


async def test_a_state_shows_the_net_as_landed():
    yard = await Yard.returned()
    bay = (await yard.h.send("get_state", yard.at(1), land=False))[-1]["result"]
    assert bay["marking"]["places"]["Loaded"]["count"] == 1 and bay["transitions"]["Load"]["in_flight"] == []
    yard.close()


@pytest.mark.parametrize("scene", [
    {}, {"breaks": True}, {"fails": True}, {"fails": True, "waited_for": False}, {"fails": True, "breaks": True},
    {"until": "2026-12-23T09:00:10.000Z"},
], ids=["Load landed", "Load failed", "the key failed", "the key failed and none waits", "both failed", "past until"])
async def test_a_run_s_next_turn_is_taken_after_the_landing_as_where_the_wake_came_first(scene):
    """The turn fires ``Ring``, unless what landed stopped the run, or ``Load`` returned only
    after the run's ``until``, which leaves it no turn more."""
    ways = []
    for wakes_first in (False, True):
        yard = await Yard.returned(runs=True, rings=True, **scene)
        landings = [await each.coroutine for each in yard.h.pending]
        yard.h.pending = []
        [turn] = [each for each in landings if each.wake is None]
        wake = [each for each in landings if each.wake is not None][-1]  # in the place of any before it
        lines: list[dict] = []
        for landing in (wake, turn) if wakes_first else (turn,):
            lines += await yard.h._follow(await yard.h.owner.completed(landing), False)
        ways.append((yard.said(lines), yard.asked))
        yard.close()
    assert ways[0] == ways[1]
    order = words(ways[0][0])
    assert order[0] == ("nested failed" if "breaks" in scene else "nested landed")
    if scene:
        assert order[-1] == "execution_stopped" and "launched" not in order
    else:
        assert order.index("answer 2") < order.index("launched"), "answered before the turn"


def loading_with_tries(load, **more: Any) -> Harness:
    """The runner on a net whose ``Load`` runs ``load`` and whose ``Pack`` fails, its next try due
    a second on, on a clock that stands still, so that a due try waits for a request."""
    def pack(crate: int) -> int:
        raise ValueError("dropped")

    @petri_net(name="tries")
    def tries() -> Net:
        return NetOperations.build([
            Place("Crates", int, [1, 2]), Place("Loaded", int),
            Transition("Load", load, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")], **more),
            Transition("Pack", pack, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")],
                       inline=True, tries=3, wait_between_tries=Timings.after(SECOND)),
        ])

    return Harness(tries, real_time=ManualTime(NINE))


async def test_a_wake_whose_return_a_request_landed_changes_nothing():
    """The ``advance`` landed ``Load`` and made a try of ``Pack`` due, which the wake that comes
    then leaves, as where it came first."""
    async def left(wakes_first: bool) -> list[str]:
        go_on = asyncio.Event()

        async def load(crate: int) -> int:
            await go_on.wait()
            return crate

        h = loading_with_tries(load)
        await h.send("load", {"net": "tries", "clock": STILL}, land=False)
        assert "try_failed" in methods(await h.send("fire", {"transition": "Pack"}, land=False))
        await h.send("fire", {"transition": "Load"}, land=False)
        go_on.set()
        landing = await h.pending.pop().coroutine
        lines = methods((await h.owner.completed(landing)).lines) if wakes_first else []
        lines += methods(await h.send("advance", {}, land=False))
        if not wakes_first:
            assert (await h.owner.completed(landing)).lines == []
        assert h.pending == [] and "try_launched" in methods(await h.send("fire", {"transition": "Load"}, land=False))
        return lines

    assert await left(False) == await left(True) == ["landed", "clock", "result"]


async def test_an_abandoned_function_s_return_a_request_told_changes_nothing_as_it_is_handed_in():
    """As for a wake: the try of ``Pack`` the ``advance`` made due is left."""
    held = Held()
    h = loading_with_tries(lambda crate: held.function(crate), real_time_limit=5)
    await h.send("load", {"net": "tries", "clock": STILL}, land=False)
    await h.send("fire", {"transition": "Load"}, land=False)
    assert await asyncio.to_thread(held.begun.wait, 10)
    h.real_time.move_on(6 * SECOND)
    assert "failed" in methods(await h.send("step", land=False)), "refused, once it has failed Load"
    held.go_on.set()
    returned = await h.returning.pop()
    assert methods(await h.send("fire", {"transition": "Pack"}, land=False))[0] == "function_returned"
    assert "clock" in methods(await h.send("advance", {}, land=False))
    assert (await h.owner.function_returned(returned)).lines == []
    assert "try_launched" in methods(await h.send("fire", {"transition": "Load"}, land=False))
    for launch in h.pending:
        launch.coroutine.close()


def belt(function, **more: Any) -> Harness:
    """The runner on ``Orders -(Pack)-> Packed``."""
    @petri_net(name="belt")
    def build() -> Net:
        return NetOperations.build([
            Place("Orders", int, [1, 2, 3]), Place("Packed", int),
            Transition("Pack", function, inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("order", "Packed")], **more),
        ])

    return Harness(build, real_time=ManualTime(NINE))


class Held:
    """A transition function on a thread that waits, once it has ``begun``, for ``go_on``."""

    def __init__(self) -> None:
        self.begun, self.go_on = threading.Event(), threading.Event()

    def function(self, order: int) -> int:
        self.begun.set()
        assert self.go_on.wait(10)
        return order


@pytest.mark.parametrize("method, after", [("get_state", ["launched", "enabled"]), ("stop", [])])
async def test_a_run_s_next_turn_comes_after_the_request_so_that_a_stop_is_heard_first(method, after):
    """The run's own ``Pack``, on a thread, has returned: it lands first, and the next is
    launched after the answer, or not at all."""
    held = Held()
    h = belt(held.function)
    await h.send("load", {"net": "belt", "clock": STILL}, land=False)
    assert "launched" in methods(await h.send("start", land=False))
    held.go_on.set()
    landing = await h.pending.pop().coroutine
    lines = methods(await h.send(method, land=False))
    assert lines == ["landed", "enabled", "result", *after]
    assert (await h.owner.completed(landing)).lines == []
    for launch in h.pending:
        launch.coroutine.close()


async def test_the_return_of_an_abandoned_function_is_told_first_and_once():
    """``Pack`` ran out of time and its function has returned since. The request is then
    served on a net that launches again, and the return handed in later changes nothing."""
    ways = []
    for return_first in (False, True):
        held = Held()
        h = belt(held.function, real_time_limit=5)
        await h.send("load", {"net": "belt", "clock": STILL}, land=False)
        await h.send("fire", land=False)
        assert await asyncio.to_thread(held.begun.wait, 10)
        h.real_time.move_on(6 * SECOND)
        await h.send("step", land=False)  # refused, once it has failed Pack
        held.go_on.set()
        returned = await h.returning.pop()
        lines = methods((await h.owner.function_returned(returned)).lines) if return_first else []
        lines += methods(await h.send("fire", land=False))
        if not return_first:
            assert (await h.owner.function_returned(returned)).lines == []
        ways.append(lines)
        for launch in h.pending:
            launch.coroutine.close()
    assert ways[0] == ways[1] == ["function_returned", "enabled", "launched", "enabled", "result"]


async def test_a_limit_that_has_passed_is_no_return():
    """A read leaves the firing in flight; a request whose own call lands fails it there."""
    held = Held()
    h = belt(held.function, real_time_limit=5)
    await h.send("load", {"net": "belt", "clock": STILL}, land=False)
    await h.send("fire", land=False)
    assert await asyncio.to_thread(held.begun.wait, 10)
    h.real_time.move_on(6 * SECOND)
    assert methods(await h.send("get_state", land=False)) == ["result"]
    lines = await h.send("fire", land=False)
    assert methods(lines) == ["failed", "enabled", "error"] and lines[0]["params"]["kind"] == "timed_out"
    held.go_on.set()
    assert "function_returned" in methods(await h.returned())
    for launch in h.pending:
        launch.coroutine.close()
