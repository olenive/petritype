"""The protocol runner over nested nets (PROTOCOL.md §12), driven through
``Owner`` directly: what the shared transcript ``05_nested_nets.json`` cannot
show, chiefly the reads that wait while a transition function holds the token
they would read through, and the snapshots a firing inside an inner net leaves
for its ancestors.
"""

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.tokens_as_nets.transit import transit  # noqa: E402
from petritype import ManualTime, PassOn, Results, petri_net  # noqa: E402
from petritype.core.net_components import (  # noqa: E402
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
    SubnetPlace,
)
from petritype.core.filters import Filters, Guards  # noqa: E402
from petritype.core.serialisation import Templates  # noqa: E402
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402
from petritype.runtime import ControlSpec, Replace, SetTokens  # noqa: E402
from tests.firing_helpers import HeldStarts
from saved_form_helpers import saved_form

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 10, 9, 9, 0, 0, tzinfo=timezone.utc)
# The thread limit a net is loaded with where a line tells it.
THREADS = 4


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
        out = await self.owner.handle(request)
        return await self._follow(out, land)

    async def land(self):
        """Await the oldest held launch, hand its landing back, and follow what is
        handed out then and what is still held."""
        assert self.pending, "nothing in flight"
        held, self.pending = self.pending, []
        out = await self.owner.completed(await held[0].coroutine)
        return await self._follow(out, True, held[1:])

    async def _follow(self, out, land, held=()):
        lines = list(out.lines)
        queue = [*held, *out.launches]
        if not land:
            self.pending.extend(queue)
            return lines
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines


def methods(lines):
    return [line.get("method") or ("result" if "result" in line else "error") for line in lines]


def step(place, token, net):
    """One step of a path (PROTOCOL.md §12.1): the net ``net`` in token ``token`` of ``place``."""
    return {"place": place, "token": token, "net": net}


def message(lines):
    assert "error" in lines[-1], lines
    return lines[-1]["error"]["message"]


def result(lines):
    assert "result" in lines[-1], lines
    return lines[-1]["result"]


def error(lines):
    assert "error" in lines[-1], lines
    return lines[-1]["error"]["code"]


def fired(lines):
    """The one firing a ``fire`` answered with, its F (PROTOCOL.md §6.3)."""
    [firing] = result(lines)["firings"]
    return firing


def told(**degrees):
    """An ``enabled``'s transitions: each named with its enabling degree, none waiting
    for a free token or a thread, and firable when its degree is above 0."""
    return {
        name: {"enabling_degree": degree, "waiting_for_free_token": False, "firable": degree > 0,
               "waiting_for_thread": False}
        for name, degree in degrees.items()
    }


def held_line(marking_stamp, *holders, places=None):
    """A ``held`` line as a ``nested`` wrapper carries it (PROTOCOL.md §7.1): who holds
    the net, each holder ``(firing, transition)``, at the net's own stamp."""
    params = {"held_by": [{"firing": firing, "transition": transition} for firing, transition in holders]}
    if places is not None:
        params["places"] = places
    return {"method": "held", "params": {**params, "marking_stamp": marking_stamp, "running": False, "running_stamp": 0}}


def thread_limit(*in_use):
    """An ``enabled``'s ``threads``: the thread limit and the threads in use, as
    ``(per_thread, count)`` pairs."""
    return {"limit": THREADS, "in_use": [list(pair) for pair in in_use]}


# --- a small nested net with a slow outer transition function ---------------------------------


def tick(x: int) -> int:
    return x + 1


@Templates.template("Counter")
def build_counter(low: tuple[int, ...] = ()) -> Net:
    """A counter that starts with ``low`` to count. ``Low`` is its port: the
    runner injects there when every net around the counter is declared exposed, and
    the outer transition functions put there."""
    return NetOperations.build([
        Place("Low", int, list(low), port=True),
        Transition("Up", tick, inputs=[Arcs.take("x", "Low")], outputs=[Arcs.output("high", "High")]),
        Place("High", int),
    ])


class Box(BaseModel):
    label: str
    counter: Net

    def __petritype_nets__(self):
        return {"counter": self.counter}


GATE = {"open": None}  # an Event the slow transition function waits on, set per test


async def fill(box: Box) -> PassOn[Box]:
    """Reach inside the box, wait until the test lets the transition function
    finish, and pass the box on back to the shelf."""
    NestedNets.put(box.counter, "Low", [10])
    await GATE["open"].wait()
    return PassOn(box)


def seed_box(label: str, low: list[int]) -> Box:
    return Box(label=label, counter=build_counter(tuple(low)))


def filling(fill: bool) -> bool:
    return fill


@petri_net(name="boxes", description="Boxes holding counters")
def boxes(exposed: bool = False) -> Net:
    """Outer first, so that ``Fill``, once its guard lets it, fires before the
    counters it reaches into. ``exposed`` declares it exposed, so that the runner
    reaches the counters' ports: an encapsulated net shields the nets inside it."""
    return NetOperations.build([
        Place("Shelf", Box, [seed_box("a", [1]), seed_box("b", [2])], nested=True, stepping="outer_first"),
        Place("Spare", Box, [seed_box("c", [])], nested=True, stepping="outer_first", port=True),
        Transition(
            "Fill", fill, guard=Guards.function(filling),
            inputs=[Arcs.take("box", "Shelf", reaches=("Low",))],
            outputs=[Arcs.output("box", "Shelf", passes_on="box")],
        ),
    ], params={"fill": False}, exposed=exposed)


async def loaded_boxes(exposed: bool = False):
    harness = Harness(boxes)
    await harness.send("load", {"net": "boxes", "params": {"exposed": exposed}, "threads": THREADS})
    state = result(await harness.send("get_state"))
    shelf = state["marking"]["places"]["Shelf"]["tokens"]
    spare = state["marking"]["places"]["Spare"]["tokens"]
    return harness, shelf, spare


# --- reads during an outer transition function that holds the token -----------------------------


class TestReadsWhileHeld:

    async def test_a_held_inner_net_is_read_at_once_as_it_stood_and_names_its_holder(self):
        harness, shelf, spare = await loaded_boxes()
        held = shelf[0]["nets"][0]["nested_id"]
        free = spare[0]["nets"][0]["nested_id"]
        GATE["open"] = asyncio.Event()
        await harness.send("set_param", {"param": "fill", "value": True})
        lines = await harness.send("fire", land=False)
        assert methods(lines) == ["launched", "nested", "enabled", "result"]
        assert lines[1]["params"]["nested_id"] == held and lines[1]["params"]["event"] == held_line(1, (1, "Fill")), (
            "the box taken, its counter is told who holds it, on its own stream"
        )
        assert lines[2]["params"]["transitions"] == told(Fill=0), "Fill, in flight, is not enabled"
        assert "threads" not in lines[2]["params"], "an async transition function uses no thread"
        assert result(lines)["firings"] == [{"firing": 1, "transition": "Fill"}], "answered at launch"
        # The box the transition function took: its counter is read at once by nested_id, as
        # it stood at the launch, naming the firing that holds it; a path through it names
        # no net.
        held_state = result(await harness.send("get_state", {"nested_id": held}))
        assert held_state["held_by"] == [{"firing": 1, "transition": "Fill"}]
        assert held_state["marking"]["places"]["Low"]["count"] == 1, "the transition function's writes land with its firing"
        [refused] = await harness.send("get_state", {"path": [step("Shelf", shelf[0]["id"], "counter")]})
        assert refused["error"]["code"] == "unknown_net"
        # A box the transition function does not hold: read at once, live, held by none.
        free_state = result(await harness.send("get_state", {"nested_id": free}))
        assert free_state["net"] == "counter" and free_state["nested_id"] == free and "held_by" not in free_state
        # The taken box is in no place until the landing.
        assert error(await harness.send("get_token", {"id": shelf[0]["id"]})) == "unknown_token"
        # The other box on the shelf is served from the outer snapshot at once.
        other = result(await harness.send("get_token", {"id": shelf[1]["id"]}))
        assert other["nets"][0]["count"] == 1
        GATE["open"].set()
        lines = await harness.land()
        assert methods(lines)[:3] == ["nested", "landed", "nested"], lines
        assert lines[0]["params"]["event"]["method"] == "added", "what the transition function put inside"
        assert lines[2]["params"]["event"] == held_line(3), "let go, after what the transition function wrote"
        assert [[entry["arc"], entry["place"], entry["id"]] for entry in lines[1]["params"]["produced"]] == [
            ["box", "Shelf", shelf[0]["id"]],
        ], "passed on"
        assert not [line for line in lines if "result" in line], "no read waited for the landing"
        landed_state = result(await harness.send("get_state", {"nested_id": held}))
        assert landed_state["marking"]["places"]["Low"]["count"] == 2 and "held_by" not in landed_state
        by_path = result(await harness.send("get_state", {"path": [step("Shelf", shelf[0]["id"], "counter")]}))
        assert by_path == landed_state, "the box passed on keeps its id, so its path names it again"
        # Passed on, the box is back where it was, under its id, first on the shelf.
        after = result(await harness.send("get_state"))["marking"]["places"]["Shelf"]["tokens"]
        assert [token["id"] for token in after] == [token["id"] for token in shelf]
        assert result(await harness.send("get_token", {"id": shelf[0]["id"]}))["nets"][0]["count"] == 2

    async def test_a_read_of_an_inner_net_during_an_inner_transition_function_comes_from_its_snapshot(self, monkeypatch):
        """A ``fire`` with ``wait`` whose turn falls to a net inside is answered at that
        firing's landing, so while the inner transition function runs the reads come
        first."""
        harness, shelf, spare = await loaded_boxes()
        nested_id = shelf[0]["nets"][0]["nested_id"]
        path = [step("Shelf", shelf[0]["id"], "counter")]
        starts = HeldStarts(monkeypatch)
        lines = await harness.send("fire", {"wait": True}, land=False)
        assert methods(lines) == ["nested", "enabled", "nested"], "no answer until the inner firing lands"
        assert [lines[0]["params"]["event"]["method"], lines[2]["params"]["event"]["method"]] == ["launched", "enabled"]
        assert lines[1]["params"]["transitions"] == {} and lines[1]["params"]["threads"] == thread_limit((1, 1)), (
            "the loaded net's enabled tells the thread the inner transition function uses, before the inner net's"
        )
        assert lines[2]["params"]["event"]["params"]["transitions"] == told(Up=0), "Up, in flight, is not enabled"
        assert [lines[0]["params"]["nested_id"], lines[2]["params"]["nested_id"]] == [nested_id, nested_id]
        inner = result(await harness.send("get_state", {"nested_id": nested_id}))
        assert inner["marking"]["places"]["Low"]["count"] == 0, "the token the firing takes is gone from the snapshot"
        assert [entry["firing"] for entry in inner["transitions"]["Up"]["in_flight"]] == [1]
        outer = result(await harness.send("get_state"))
        assert outer["marking"]["places"]["Shelf"]["count"] == 2, "the outer snapshot, with the holding box rendered"
        holding = result(await harness.send("get_token", {"id": shelf[0]["id"]}))
        assert holding["nets"][0]["count"] == 0, "answered at once, without the token the inner firing took"
        starts.open.set()
        lines = await harness.land()
        assert lines[0]["method"] == "nested" and lines[0]["params"]["event"]["method"] == "landed"
        produced = lines[0]["params"]["event"]["params"]["produced"]
        assert lines[1:] == [
            {"method": "enabled", "params": {"transitions": {}, "threads": thread_limit(), "marking_stamp": 0,
                                             "running": False, "running_stamp": 0}},
            {"id": "3", "result": {"firings": [{
                "firing": 1, "transition": "Up", "path": path, "nested_id": nested_id, "status": "landed",
                "produced": produced,
            }], "marking_stamp": 0, "running": False, "running_stamp": 0}},
        ], "the fire is answered after the landing"
        assert produced == [{"arc": "high", "place": "High", "id": "2", "label": "2"}]

    async def test_a_read_arc_holds_the_inner_net_and_the_outer_state_shows_it_from_before_the_transition_function(self):
        """A transition function that read the box only reads its net: the net is
        held, read at once by nested_id and by path, naming the firing that holds
        it."""
        gate = asyncio.Event()
        modified = asyncio.Event()
        seen = []

        async def inspect_and_push(trigger: int, box: Box) -> int:
            seen.append(list(box.counter.place("Low").tokens))
            modified.set()
            await gate.wait()
            return trigger

        @petri_net(name="read-nested")
        def read_nested() -> Net:
            return NetOperations.build([
                Place("Triggers", int, [1]),
                Place(
                    "Shelf",
                    Box,
                    [seed_box("first", [1]), seed_box("second", [2])],
                    nested=True,
                    stepping="outer_first",
                ),
                Place("Done", int),
                Transition(
                    "Inspect", inspect_and_push,
                    inputs=[Arcs.take("trigger", "Triggers"), Arcs.read("box", "Shelf")],
                    outputs=[Arcs.output("done", "Done")],
                ),
            ])

        harness = Harness(read_nested)
        await harness.send("load", {"net": "read-nested"})
        shelf = result(await harness.send("get_state"))["marking"]["places"]["Shelf"]["tokens"]
        held_box_id = shelf[0]["id"]
        held_net_id = shelf[0]["nets"][0]["nested_id"]
        free_box_id = shelf[1]["id"]
        free_net_id = shelf[1]["nets"][0]["nested_id"]

        await harness.send("fire", land=False)
        task = asyncio.create_task(harness.pending.pop(0).coroutine)
        await modified.wait()

        # Inner net of the read arc's token is held: read at once by nested_id and by path.
        by_id = result(await harness.send("get_state", {"nested_id": held_net_id}))
        by_path = result(await harness.send("get_state", {"path": [step("Shelf", held_box_id, "counter")]}))
        assert by_id == by_path and by_id["held_by"] == [{"firing": 1, "transition": "Inspect"}]
        assert by_id["marking"]["places"]["Low"]["count"] == 1
        # The token the transition function reads is not a read into its net: answered at
        # once.
        assert result(await harness.send("get_token", {"id": held_box_id}))["nets"][0]["count"] == 1

        # Outer get_state answers immediately using the snapshot captured eagerly before the transition
        # function ran (count == 1).
        mid_outer = result(await harness.send("get_state"))
        assert mid_outer["marking"]["places"]["Shelf"]["tokens"][0]["nets"][0]["count"] == 1

        # Unread sibling token and its inner net answer immediately.
        assert result(await harness.send("get_state", {"nested_id": free_net_id}))["marking"]["places"]["Low"]["count"] == 1
        assert result(await harness.send("get_token", {"id": free_box_id}))["nets"][0]["count"] == 1

        gate.set()
        landing = await task
        lines = await harness._follow(await harness.owner.completed(landing), True)
        assert not [line for line in lines if "result" in line], "no read waited for the landing"
        assert seen == [[1]]
        after = result(await harness.send("get_state", {"nested_id": held_net_id}))
        assert after["marking"]["places"]["Low"]["count"] == 1 and "held_by" not in after

    async def test_a_read_with_a_filter_holds_only_the_inner_net_it_matched(self):
        gate = asyncio.Event()
        modified = asyncio.Event()

        async def inspect_match(trigger: int, box: Box) -> int:
            modified.set()
            await gate.wait()
            return trigger

        @petri_net(name="filtered-read-nested")
        def filtered_read_nested() -> Net:
            return NetOperations.build([
                Place("Triggers", int, [1]),
                Place(
                    "Shelf",
                    Box,
                    [seed_box("alpha", [1]), seed_box("beta", [2])],
                    keys=("label",),
                    nested=True,
                    stepping="outer_first",
                ),
                Place("Done", int),
                Transition(
                    "Inspect", inspect_match,
                    inputs=[
                        Arcs.take("trigger", "Triggers"),
                        Arcs.read("box", "Shelf", filter=Filters.equal("label", "beta")),
                    ],
                    outputs=[Arcs.output("done", "Done")],
                ),
            ])

        harness = Harness(filtered_read_nested)
        await harness.send("load", {"net": "filtered-read-nested"})
        shelf = result(await harness.send("get_state"))["marking"]["places"]["Shelf"]["tokens"]
        alpha_net_id = shelf[0]["nets"][0]["nested_id"]
        beta_box_id = shelf[1]["id"]
        beta_net_id = shelf[1]["nets"][0]["nested_id"]

        await harness.send("fire", land=False)
        task = asyncio.create_task(harness.pending.pop(0).coroutine)
        await modified.wait()

        # Matched token ("beta") is held; non-matching front token ("alpha") is free.
        assert result(await harness.send("get_state", {"nested_id": beta_net_id}))["held_by"] == [
            {"firing": 1, "transition": "Inspect"},
        ]
        # The matched token itself is not a read into its net: answered at once.
        assert result(await harness.send("get_token", {"id": beta_box_id}))["nets"][0]["count"] == 1
        alpha = result(await harness.send("get_state", {"nested_id": alpha_net_id}))
        assert alpha["marking"]["places"]["Low"]["count"] == 1 and "held_by" not in alpha

        gate.set()
        landing = await task
        lines = await harness._follow(await harness.owner.completed(landing), True)
        assert not [line for line in lines if "result" in line], "no read waited for the landing"
        assert result(await harness.send("get_state", {"nested_id": beta_net_id}))["marking"]["places"]["Low"]["count"] == 1

    async def test_a_survey_arc_holds_every_inner_net_in_its_place(self):
        gate = asyncio.Event()
        modified = asyncio.Event()

        async def inspect_all(trigger: int, boxes: list[Box]) -> int:
            modified.set()
            await gate.wait()
            return trigger

        @petri_net(name="survey-nested")
        def survey_nested() -> Net:
            return NetOperations.build([
                Place("Triggers", int, [1]),
                Place(
                    "Shelf",
                    Box,
                    [seed_box("a", [1]), seed_box("b", [2])],
                    nested=True,
                    stepping="outer_first",
                ),
                Place(
                    "Spare",
                    Box,
                    [seed_box("c", [3])],
                    nested=True,
                    stepping="outer_first",
                ),
                Place("Done", int),
                Transition(
                    "InspectAll", inspect_all,
                    inputs=[
                        Arcs.take("trigger", "Triggers"),
                        Arcs.read("boxes", "Shelf", list_of="all"),
                    ],
                    outputs=[Arcs.output("done", "Done")],
                ),
            ])

        harness = Harness(survey_nested)
        await harness.send("load", {"net": "survey-nested"})
        places = result(await harness.send("get_state"))["marking"]["places"]
        shelf_nets = [t["nets"][0]["nested_id"] for t in places["Shelf"]["tokens"]]
        spare_net = places["Spare"]["tokens"][0]["nets"][0]["nested_id"]

        await harness.send("fire", land=False)
        task = asyncio.create_task(harness.pending.pop(0).coroutine)
        await modified.wait()

        # Both inner nets in Shelf are held; Spare is untouched; all answer at once.
        for nid in shelf_nets:
            assert result(await harness.send("get_state", {"nested_id": nid}))["held_by"] == [
                {"firing": 1, "transition": "InspectAll"},
            ]
        spare = result(await harness.send("get_state", {"nested_id": spare_net}))
        assert spare["marking"]["places"]["Low"]["count"] == 1 and "held_by" not in spare

        gate.set()
        landing = await task
        await harness._follow(await harness.owner.completed(landing), True)
        for nid in shelf_nets:
            assert result(await harness.send("get_state", {"nested_id": nid}))["marking"]["places"]["Low"]["count"] == 1


# --- addressing, results and lifetime ----------------------------------------------------------


class TestAddressing:

    async def test_inner_state_names_and_stamps(self):
        harness, shelf, spare = await loaded_boxes()
        nested_id = shelf[1]["nets"][0]["nested_id"]
        path = [step("Shelf", shelf[1]["id"], "counter")]
        assert shelf[1]["nets"][0]["path"] == path, "a token's nets name their path from the loaded net"
        by_id = result(await harness.send("get_state", {"nested_id": nested_id}))
        by_path = result(await harness.send("get_state", {"path": path}))
        assert by_id == by_path
        assert (by_id["net"], by_id["generation"], by_id["path"], by_id["nested_id"], by_id["template"]) == (
            "counter", 1, path, nested_id, "Counter",
        )
        assert by_id["marking_stamp"] == 0
        assert by_id["topology"]["places"][0] == {"name": "Low", "type_name": "int", "serializable": True, "port": True}
        assert result(await harness.send("get_state"))["topology"]["places"][0] == {
            "name": "Shelf", "type_name": "Box", "serializable": True, "nested": True, "stepping": "outer_first",
        }

    async def test_fire_fires_inner_nets_in_order_and_stamps_are_per_net(self):
        harness, shelf, spare = await loaded_boxes()
        first, second = (token["nets"][0]["nested_id"] for token in shelf)
        lines = await harness.send("fire", {"wait": True})
        assert lines[0]["params"]["nested_id"] == first
        assert lines[0]["params"]["path"] == [step("Shelf", shelf[0]["id"], "counter")]
        assert result(lines) == {"firings": [{
            "firing": 1, "transition": "Up", "path": [step("Shelf", shelf[0]["id"], "counter")], "nested_id": first,
            "status": "landed", "produced": [{"arc": "high", "place": "High", "id": "2", "label": "2"}],
        }], "marking_stamp": 0, "running": False, "running_stamp": 0}, "answered at its landing"
        assert lines[0]["params"]["event"]["params"]["marking_stamp"] == 1, "the inner net's own stamp"
        assert lines[0]["params"]["marking_stamp"] == 0, "the outer net's, unmoved"
        lines = await harness.send("fire", {"wait": True})
        assert lines[0]["params"]["nested_id"] == second
        assert (fired(lines)["nested_id"], fired(lines)["firing"]) == (second, 1), "each net counts its own firings"
        assert result(await harness.send("fire", {"wait": True}))["firings"] == []
        # Progress is per net (§5.4): the outer net fired nothing of its own.
        outer = result(await harness.send("get_state"))
        assert outer["progress"] == {
            "counts": {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}, "last_landed": None, "last_progress_at": None,
        }
        once = {"reserved": 1, "launched": 1, "landed": 1, "failed": 0}
        for nested_id in (first, second):
            state = result(await harness.send("get_state", {"nested_id": nested_id}))
            assert (state["progress"]["counts"], state["progress"]["last_landed"]) == (once, "Up")
            assert state["transitions"]["Up"]["counts"] == once

    async def test_an_entry_of_nets_carries_the_stamp_its_net_stands_at(self):
        """§12.2: wherever a token is listed whole, its ``nets`` say the ``marking_stamp``
        the inner net's own state says, a net a firing holds, listed with that firing's
        tokens, among them; and ``get_token`` says that of the net the token is in."""
        harness, shelf, spare = await loaded_boxes()
        ids = {token["id"]: token["nets"][0]["nested_id"] for token in shelf + spare}

        async def stands_at(token_id):
            return result(await harness.send("get_state", {"nested_id": ids[token_id]}))["marking_stamp"]

        def stamps(tokens):
            return {token["id"]: token["nets"][0]["marking_stamp"] for token in tokens}

        assert stamps(shelf + spare) == dict.fromkeys(ids, 0)
        await harness.send("fire")  # the first box's counter counts: launched, landed
        now = {token_id: await stands_at(token_id) for token_id in ids}
        assert now == {shelf[0]["id"]: 2, shelf[1]["id"]: 0, spare[0]["id"]: 0}
        state = result(await harness.send("get_state"))
        places = state["marking"]["places"]
        assert stamps(places["Shelf"]["tokens"] + places["Spare"]["tokens"]) == now
        page = result(await harness.send("get_place_tokens", {"place": "Shelf"}))["tokens"]
        found = [match["token"] for match in result(await harness.send("query"))["matches"]]
        assert stamps(page) == {token["id"]: now[token["id"]] for token in shelf} and stamps(found) == now
        one = result(await harness.send("get_token", {"id": shelf[0]["id"]}))
        assert stamps([one]) == {shelf[0]["id"]: 2}, "the inner net's"
        assert one["marking_stamp"] == state["marking_stamp"] == 0, "the net the box is in, unmoved"
        counted = result(await harness.send("get_token", {"id": "2", "nested_id": ids[shelf[0]["id"]]}))
        assert (counted["place"], counted["marking_stamp"]) == ("High", 2), "that of the net named"

        GATE["open"] = asyncio.Event()
        await harness.send("set_param", {"param": "fill", "value": True})
        await harness.send("fire", {"transition": "Fill"}, land=False)
        [flying] = result(await harness.send("get_state", land=False))["transitions"]["Fill"]["in_flight"]
        assert stamps(flying["tokens"]) == {shelf[0]["id"]: 3}, "told held, which counts"
        assert await stands_at(shelf[0]["id"]) == 3
        GATE["open"].set()
        await harness.land()

    async def test_a_running_net_stops_when_nothing_fires_anywhere(self):
        harness, shelf, spare = await loaded_boxes()
        lines = await harness.send("start")
        assert methods(lines)[-1] == "execution_stopped"
        assert [line["params"]["event"]["params"]["transition"] for line in lines if line.get("method") == "nested"
                and line["params"]["event"]["method"] == "launched"] == ["Up", "Up"]

    async def test_inject_and_get_token_in_an_inner_net(self):
        """Inside boxes declared exposed. Inside encapsulated ones the runner reaches no
        counter, at its port either."""
        encapsulated, _shelf, spare = await loaded_boxes()
        refused = await encapsulated.send("inject", {"place": "Low", "nested_id": spare[0]["nets"][0]["nested_id"], "token": 5})
        assert error(refused) == "encapsulated_net" and "is inside net" in message(refused)
        harness, shelf, spare = await loaded_boxes(exposed=True)
        nested_id = spare[0]["nets"][0]["nested_id"]
        lines = await harness.send("inject", {"place": "Low", "nested_id": nested_id, "token": 5})
        assert methods(lines) == ["nested", "nested", "result"]
        assert lines[0]["params"]["event"]["method"] == "added" and lines[1]["params"]["event"]["method"] == "enabled"
        injected = result(lines)
        assert injected["marking_stamp"] == 1
        token = result(await harness.send("get_token", {"id": injected["id"], "nested_id": nested_id}))
        assert (token["value"], token["nested_id"], token["place"]) == (5, nested_id, "Low")
        # Ids are per net: the same id names a box on the outer shelf.
        assert result(await harness.send("get_token", {"id": injected["id"]}))["place"] == "Shelf"
        assert error(await harness.send("inject", {"place": "Low", "nested_id": nested_id, "token": "5"})) == "invalid_token"

    async def test_inject_a_nested_token_rebuilds_its_net_from_the_template(self):
        harness, shelf, spare = await loaded_boxes()
        lines = await harness.send("inject", {"place": "Spare", "token": {
            "label": "d", "counter": saved_form(build_counter(), {"Low": [7]}),
        }})
        assert methods(lines) == ["added", "result"]
        token = result(await harness.send("get_token", {"id": result(lines)["id"]}))
        assert token["nets"][0]["template"] == "Counter" and token["nets"][0]["count"] == 1
        assert token["value"]["counter"]["marking"] == {"Low": [7], "High": []}
        assert error(await harness.send("inject", {"place": "Spare", "token": {
            "label": "e", "counter": {"template": "Nowhere", "marking": {}},
        }})) == "invalid_token"

    async def test_get_log_by_net(self):
        """An inner firing's ``started_at`` is its ``launched_at``, as for the loaded net's."""
        harness, shelf, spare = await loaded_boxes()
        first = shelf[0]["nets"][0]["nested_id"]
        lines = await harness.send("fire") + await harness.send("fire")
        [launched] = [line["params"]["event"]["params"] for line in lines if line.get("method") == "nested"
                      and line["params"]["nested_id"] == first and line["params"]["event"]["method"] == "launched"]
        entries = result(await harness.send("get_log", {"nested_id": first}))["entries"]
        assert [(e["seq"], e["transition"], e["nested_id"]) for e in entries] == [(1, "Up", first)]
        assert entries[0]["started_at"] == launched["launched_at"]
        assert entries[0]["path"] == [step("Shelf", shelf[0]["id"], "counter")]
        assert [e["seq"] for e in result(await harness.send("get_log"))["entries"]] == [1, 2]
        by_path = await harness.send("get_log", {"path": [step("Shelf", shelf[0]["id"], "counter")]})
        assert result(by_path)["entries"] == entries

    async def test_errors(self):
        harness, shelf, spare = await loaded_boxes()
        nested_id = shelf[0]["nets"][0]["nested_id"]
        assert error(await harness.send("get_state", {"nested_id": "999"})) == "unknown_net"
        assert error(await harness.send("get_state", {"path": [step("Attic", "1", "counter")]})) == "unknown_net"
        assert error(await harness.send("get_state", {"path": [], "nested_id": nested_id})) == "invalid_params"
        assert error(await harness.send("switch_on", {"transition": "Fill", "nested_id": nested_id})) == "invalid_params"
        assert error(await harness.send("switch_on", {"transition": "Fill", "path": []})) == "invalid_params"
        assert error(await harness.send("set_param", {"param": "fill", "value": 1})) == "invalid_params"
        assert error(await harness.send("set_param", {"param": "speed", "value": 1})) == "invalid_params"

    async def test_the_empty_path_names_the_loaded_net(self):
        harness, shelf, spare = await loaded_boxes()
        by_path = result(await harness.send("get_state", {"path": []}))
        assert by_path == result(await harness.send("get_state")), "the same read, with no path or nested_id in it"
        assert by_path["net"] == "boxes" and "path" not in by_path and "nested_id" not in by_path
        page = result(await harness.send("get_place_tokens", {"place": "Shelf", "path": []}))
        assert page["count"] == 2 and "path" not in page
        injected = result(await harness.send("inject", {"place": "Spare", "path": [], "token": {
            "label": "d", "counter": saved_form(build_counter(), {})}}))
        assert set(injected) == {"status", "id", "marking_stamp", "running", "running_stamp"}

    async def test_a_path_of_the_wrong_shape_is_invalid_params(self):
        """§12.1: a path that is not a list, a step without ``place``, a step with
        one of ``token`` and ``net`` without the other, and a step value that is
        not a string. The old text form is refused, with a message that says what
        a path is."""
        harness, shelf, spare = await loaded_boxes()
        token = shelf[0]["id"]
        text = await harness.send("get_state", {"path": f"boxes/Shelf/#{token}/counter"})
        assert error(text) == "invalid_params" and "a list of steps" in message(text)
        for path in (
            {"place": "Shelf", "token": token, "net": "counter"},   # one step, not a list of them
            ["Shelf", token, "counter"],                            # steps that are not objects
            [{"token": token, "net": "counter"}],                   # no place
            [{"place": "Shelf", "token": token}],                   # a token without its net
            [{"place": "Shelf", "net": "counter"}],                 # a net without its token
            [{"place": "Shelf", "token": int(token), "net": "counter"}],  # a token id is a string
            [{"place": 3, "token": token, "net": "counter"}],
            [{"place": "Shelf", "token": token, "net": None}],
            [step("Shelf", token, "counter"), "Low"],
        ):
            lines = await harness.send("get_state", {"path": path})
            assert error(lines) == "invalid_params", path
        lines = await harness.send("get_place_tokens", {"place": "Low", "path": [{"place": "Shelf", "token": token}]})
        assert error(lines) == "invalid_params" and "step 0" in message(lines)
        assert error(await harness.send("inject", {"place": "Low", "token": 1, "path": "boxes"})) == "invalid_params"
        assert error(await harness.send("query", {"path": 7})) == "invalid_params"

    async def test_unknown_net_names_the_step_that_failed(self):
        harness, shelf, spare = await loaded_boxes()
        token = shelf[0]["id"]
        for path, failing in (
            ([step("Attic", token, "counter")], 0),                        # no such place
            ([step("Shelf", "999", "counter")], 0),                        # no such token there
            ([step("Shelf", "01", "counter")], 0),                         # only the canonical spelling names a token
            ([step("Shelf", token, "boot")], 0),                           # the token holds no net of that name
            ([{"place": "Shelf"}], 0),                                     # a subnet step: the net has no subnet places
            ([step("Shelf", token, "counter"), step("Low", "1", "x")], 1),  # Low holds no nets
            ([step("Shelf", token, "counter"), {"place": "High"}], 1),
        ):
            lines = await harness.send("get_state", {"path": path})
            assert error(lines) == "unknown_net", path
            assert message(lines).startswith(f"step {failing} of the path:"), message(lines)
        assert result(await harness.send("get_state", {"path": [step("Shelf", token, "counter")]}))["net"] == "counter"

    async def test_reset_drops_every_inner_net(self):
        harness, shelf, spare = await loaded_boxes()
        nested_id = shelf[0]["nets"][0]["nested_id"]
        await harness.send("reset")
        assert error(await harness.send("get_state", {"nested_id": nested_id})) == "unknown_net"
        fresh = result(await harness.send("get_state"))["marking"]["places"]["Shelf"]["tokens"]
        assert fresh[0]["nets"][0]["nested_id"] != nested_id


# --- the owner's records of inner nets: kept while their tokens live, pruned after ------------------------


def discard(box: Box) -> str:
    return box.label


def keep_moving(box: Box) -> Box:
    return box


def drop_first_box(_value, net: Net):
    shelf = net.place_named("Shelf").tokens
    return SetTokens(place="Shelf", tokens=list(shelf[1:])) if shelf else None


def relabel_first_box(_value, net: Net):
    place = net.place_named("Shelf")
    return Replace("Shelf", place.token_ids[0], Box(label="relabelled", counter=place.tokens[0].counter))


class TestInnerNetRecords:

    async def test_live_inner_nets_and_subnets_keep_their_stamps_while_others_are_destroyed(self):
        """A record dropped while its net lives would be built afresh, at stamp 0.
        The net is declared exposed, so that the runner's injects reach the nets
        inside it and raise their stamps."""
        @petri_net(name="prune-test")
        def prune_test() -> Net:
            subnet = NetOperations.build([
                Place("Port", int, [1], port=True),
            ])
            return NetOperations.build([
                Place(
                    "Trash",
                    Box,
                    [seed_box("a", []), seed_box("b", []), seed_box("c", [])],
                    nested=True,
                    stepping="outer_first",
                ),
                Place(
                    "Keep",
                    Box,
                    [seed_box("keeper", [])],
                    nested=True,
                    stepping="outer_first",
                ),
                Place("Moved", Box, [], nested=True, stepping="outer_first"),
                Place("Log", str),
                SubnetPlace("Sub", subnet),
                Transition(
                    "Discard", discard, priority=10,
                    inputs=[Arcs.take("box", "Trash")],
                    outputs=[Arcs.output("log", "Log")],
                ),
                Transition(
                    "Move", keep_moving, priority=1,
                    inputs=[Arcs.take("box", "Keep")],
                    outputs=[Arcs.output("moved", "Moved")],
                ),
            ], exposed=True)

        harness = Harness(prune_test)
        await harness.send("load", {"net": "prune-test"})
        places = result(await harness.send("get_state"))["marking"]["places"]
        trash = [token["nets"][0]["nested_id"] for token in places["Trash"]["tokens"]]
        keeper = places["Keep"]["tokens"][0]["nets"][0]["nested_id"]
        subnet = places["Sub"]["subnet"]["nested_id"]
        await harness.send("inject", {"place": "Low", "nested_id": keeper, "token": 5})
        await harness.send("inject", {"place": "Port", "nested_id": subnet, "token": 2})

        async def stamps():
            return [result(await harness.send("get_state", {"nested_id": nested_id}))["marking_stamp"]
                    for nested_id in (keeper, subnet)]

        assert await stamps() == [1, 1]
        for destroyed in trash:
            assert fired(await harness.send("fire", {"wait": True}))["transition"] == "Discard"
            assert error(await harness.send("get_state", {"nested_id": destroyed})) == "unknown_net"
            assert await stamps() == [1, 1]
        assert fired(await harness.send("fire", {"wait": True}))["transition"] == "Move"
        assert await stamps() == [3, 1], "the keeper's net is told held and let go, and keeps its stamp"

    async def test_a_token_read_while_a_transition_function_runs_is_answered_alone_and_a_failure_lands_no_write(self):
        """The transition function holds box ``a``, taken from the inbox, and box
        ``r``, taken from the shelf to write in its counter. A ``get_token`` in box
        ``b`` answered meanwhile writes its answer alone, as every other read does: no
        ``enabled`` is compared while the transition function runs. The transition
        function fails, so what it wrote inside ``r`` never lands and is never told:
        ``failed``, each box's counter let go (``held``), and the ``enabled`` that has
        ``Fail`` back are all. Box ``a``, put back by the failure, keeps its net's
        stamp, raised by an inject before the fire and by its two ``held`` lines:
        the net is declared exposed, so that the inject reaches box ``a``'s
        counter."""
        gate = asyncio.Event()
        entered = asyncio.Event()

        async def fail_slowly(box: Box, held: Box) -> Results:
            NestedNets.put(held.counter, "Low", [6])
            entered.set()
            await gate.wait()
            raise RuntimeError("boom")

        @petri_net(name="inflight-read")
        def inflight_read() -> Net:
            net = NetOperations.build([
                Place("Inbox", Box, [seed_box("a", [])], nested=True, stepping="outer_first"),
                Place("Shelf", Box, [seed_box("r", [])], nested=True, stepping="outer_first"),
                Place("Other", Box, [seed_box("b", [3])], nested=True, stepping="outer_first"),
                Place("Out", str),
                Transition(
                    "Fail", fail_slowly,
                    inputs=[Arcs.take("box", "Inbox"), Arcs.take("held", "Shelf", reaches=("Low",))],
                    outputs=[Arcs.output("out", "Out"), Arcs.output("held", "Shelf")],
                ),
            ], exposed=True)
            return net

        harness = Harness(inflight_read)
        await harness.send("load", {"net": "inflight-read"})
        places = result(await harness.send("get_state"))["marking"]["places"]
        taken = places["Inbox"]["tokens"][0]["nets"][0]["nested_id"]
        written = places["Shelf"]["tokens"][0]["nets"][0]["nested_id"]
        free = places["Other"]["tokens"][0]["nets"][0]["nested_id"]
        await harness.send("inject", {"place": "Low", "nested_id": taken, "token": 5})
        free_token = result(await harness.send("get_state", {"nested_id": free}))["marking"]["places"]["Low"]["tokens"][0]

        await harness.send("fire", land=False)
        task = asyncio.create_task(harness.pending.pop(0).coroutine)
        await entered.wait()
        meanwhile = await harness.send("get_token", {"id": free_token["id"], "nested_id": free})
        assert [line.get("method", "answer") for line in meanwhile] == ["answer"]
        assert result(meanwhile)["value"] == 3

        gate.set()
        landing = await task
        lines = await harness._follow(await harness.owner.completed(landing), True)
        assert [line.get("method") for line in lines if "method" in line] == ["failed", "nested", "nested", "enabled"], lines
        assert [(line["params"]["nested_id"], line["params"]["event"]) for line in lines[1:3]] == [
            (taken, held_line(3)), (written, held_line(2)),
        ], "each box's counter let go, in the order the firing took them, and nothing written"
        assert lines[3]["params"]["transitions"] == told(Fail=1)
        assert "restored" not in lines[0]["params"]
        inside = result(await harness.send("get_state", {"nested_id": written}))
        assert (inside["marking"]["places"]["Low"]["count"], inside["marking_stamp"]) == (0, 2), "the write never landed"
        assert result(await harness.send("get_state", {"nested_id": taken}))["marking_stamp"] == 3

    async def test_the_owner_forgets_the_records_of_inner_nets_that_die(self):
        """Reaches inside the owner (``_loaded.inner``) on purpose: no request reads
        the record of a net that has died, since every address is resolved through
        the live nets (``unknown_net``), so dropping the record shows only as memory
        the owner gives back. A net dies here by a firing that takes its box and by
        a control that removes its box."""
        @petri_net(name="dying-boxes", controls={
            "drop_first": ControlSpec(node="Shelf", kind="button", label="Drop first", to_command=drop_first_box),
        })
        def dying_boxes() -> Net:
            return NetOperations.build([
                Place("Trash", Box, [seed_box("a", [])], nested=True, stepping="outer_first"),
                Place("Shelf", Box, [seed_box("b", []), seed_box("c", [])], nested=True),
                Place("Log", str),
                Transition("Discard", discard, inputs=[Arcs.take("box", "Trash")], outputs=[Arcs.output("log", "Log")]),
            ])

        harness = Harness(dying_boxes)
        await harness.send("load", {"net": "dying-boxes"})
        places = result(await harness.send("get_state"))["marking"]["places"]
        [a] = [int(token["nets"][0]["nested_id"]) for token in places["Trash"]["tokens"]]
        b, c = [int(token["nets"][0]["nested_id"]) for token in places["Shelf"]["tokens"]]
        assert set(harness.owner._loaded.inner) == {a, b, c}
        assert fired(await harness.send("fire", {"wait": True}))["transition"] == "Discard"
        assert set(harness.owner._loaded.inner) == {b, c}
        assert result(await harness.send("press", {"control": "drop_first"}))["status"] == "pressed"
        assert set(harness.owner._loaded.inner) == {c}

    async def test_a_control_that_replaces_a_box_by_one_around_its_counter_keeps_the_counter(self):
        """A replacement may give back the net of the token it replaces: the press is
        done, telling ``mutated``, and the counter is the net it was, under its nested
        id, its box at its old position under its old id."""
        @petri_net(name="relabelled-boxes", controls={
            "relabel_first": ControlSpec(node="Shelf", kind="button", label="Relabel", to_command=relabel_first_box),
        })
        def relabelled_boxes() -> Net:
            return NetOperations.build([Place("Shelf", Box, [seed_box("b", [1]), seed_box("c", [])], nested=True)])

        harness = Harness(relabelled_boxes)
        await harness.send("load", {"net": "relabelled-boxes"})
        shelf = harness.owner._loaded.outer.net.place("Shelf")
        counter = shelf.tokens[0].counter
        before = result(await harness.send("get_state"))["marking"]["places"]["Shelf"]["tokens"]
        records = dict(harness.owner._loaded.inner)
        lines = await harness.send("press", {"control": "relabel_first"})
        assert methods(lines) == ["mutated", "result"] and lines[0]["params"]["id"] == before[0]["id"]
        assert result(lines)["status"] == "pressed"
        after = result(await harness.send("get_state"))["marking"]["places"]["Shelf"]["tokens"]
        assert '"label":"relabelled"' in after[0]["label"] and '"label":"b"' in before[0]["label"]
        assert (after[0]["id"], after[0]["nets"]) == (before[0]["id"], before[0]["nets"]) and after[1] == before[1]
        assert shelf.tokens[0].label == "relabelled" and shelf.tokens[0].counter is counter
        kept = harness.owner._loaded.inner
        assert set(kept) == set(records) and all(kept[each] is records[each] for each in records)


# --- names that the text form of version 1 could not spell, and two depths ------------------------


class Odd(BaseModel):
    """A token whose one net has a name with a slash in it."""

    label: str
    inside: Net

    def __petritype_nets__(self):
        return {"in/side": self.inside}


def odd_inside() -> Net:
    return NetOperations.build([
        Place("#Low", int, [1]),
        Transition("Up/1", tick, inputs=[Arcs.take("x", "#Low")], outputs=[Arcs.output("high", "#High/")]),
        Place("#High/", int),
    ])


@petri_net(name="odd/names", description="Names with a slash or a leading hash")
def odd_names() -> Net:
    return NetOperations.build([
        Place("#Shelf/A", Odd, [Odd(label="o", inside=odd_inside())], nested=True),
    ])


class Nest(BaseModel):
    label: str
    inner: Net

    def __petritype_nets__(self):
        return {"inner": self.inner}


def nest_level(child: Nest | None = None) -> Net:
    """A counter with one token to count, holding ``child`` in its place ``Inside``."""
    nodes = [
        Place("Low", int, [1]),
        Transition("Up", tick, inputs=[Arcs.take("x", "Low")], outputs=[Arcs.output("high", "High")]),
        Place("High", int),
    ]
    if child is not None:
        nodes.append(Place("Inside", Nest, [child], nested=True))
    return NetOperations.build(nodes)


def ring(bell: int) -> int:
    return bell


@petri_net(name="nests", description="A bell, and a counter in a counter")
def nests() -> Net:
    middle = Nest(label="middle", inner=nest_level(Nest(label="deep", inner=nest_level())))
    return NetOperations.build([
        Place("Bell", int, [1]),
        Transition("Ring", ring, inputs=[Arcs.take("bell", "Bell")], outputs=[Arcs.output("rung", "Rung")]),
        Place("Rung", int),
        Place("Top", Nest, [middle], nested=True),
    ])


class TestNamesAndDepth:

    async def test_names_with_a_slash_or_a_leading_hash_are_addresses_like_any_other(self):
        harness = Harness(odd_names)
        await harness.send("load", {"net": "odd/names"})
        state = result(await harness.send("get_state"))
        token = state["marking"]["places"]["#Shelf/A"]["tokens"][0]
        path = [step("#Shelf/A", token["id"], "in/side")]
        assert token["nets"][0]["path"] == path and token["nets"][0]["name"] == "in/side"
        nested_id = token["nets"][0]["nested_id"]
        inner = result(await harness.send("get_state", {"path": path}))
        assert (inner["net"], inner["path"], inner["nested_id"]) == ("in/side", path, nested_id)
        assert list(inner["marking"]["places"]) == ["#Low", "#High/"]
        page = result(await harness.send("get_place_tokens", {"place": "#Low", "path": path}))
        assert page["count"] == 1 and page["path"] == path
        lines = await harness.send("fire", {"wait": True})
        wrapped = [line["params"]["path"] for line in lines if line.get("method") == "nested"]
        assert wrapped and all(each == path for each in wrapped), "the nested lines carry the path as given"
        assert (fired(lines)["path"], fired(lines)["nested_id"], fired(lines)["transition"]) == (path, nested_id, "Up/1")
        entries = result(await harness.send("get_log", {"path": path}))["entries"]
        assert [(entry["transition"], entry["path"]) for entry in entries] == [("Up/1", path)]
        inner = result(await harness.send("get_state", {"path": path}))
        once = {"reserved": 1, "launched": 1, "landed": 1, "failed": 0}
        assert (inner["progress"]["counts"], inner["progress"]["last_landed"]) == (once, "Up/1")
        assert inner["transitions"]["Up/1"]["counts"] == once
        outer = result(await harness.send("get_state"))
        assert outer["progress"]["counts"] == {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}

    async def test_progress_is_per_net_at_two_depths(self):
        harness = Harness(nests)
        await harness.send("load", {"net": "nests"})
        top = result(await harness.send("get_state"))["marking"]["places"]["Top"]["tokens"][0]
        middle_path = top["nets"][0]["path"]
        middle = result(await harness.send("get_state", {"path": middle_path}))
        deep_token = middle["marking"]["places"]["Inside"]["tokens"][0]
        deep_path = deep_token["nets"][0]["path"]
        assert deep_path == [step("Top", top["id"], "inner"), step("Inside", deep_token["id"], "inner")]
        firings = []
        while answer := result(await harness.send("fire", {"wait": True}))["firings"]:
            [firing] = answer
            firings.append((firing["transition"], firing.get("path")))
        assert firings == [("Up", deep_path), ("Up", middle_path), ("Ring", None)], "inner first, the default, at both levels"
        counts = {}
        for name, params in (("outer", {}), ("middle", {"path": middle_path}), ("deep", {"path": deep_path})):
            state = result(await harness.send("get_state", params))
            by_transition = {transition: each["counts"] for transition, each in state["transitions"].items()}
            counts[name] = (state["progress"]["counts"], state["progress"]["last_landed"], by_transition)
        once = {"reserved": 1, "launched": 1, "landed": 1, "failed": 0}
        assert counts == {
            "outer": (once, "Ring", {"Ring": once}),
            "middle": (once, "Up", {"Up": once}),
            "deep": (once, "Up", {"Up": once}),
        }, "each net counts its own firings under their own names, and none of the nets inside it"
        log = result(await harness.send("get_log", {"path": middle_path}))["entries"]
        assert [entry.get("path") for entry in log] == [deep_path, middle_path], "a net's log holds the nets inside it"
        wrong = await harness.send("get_state", {"path": [*middle_path, step("Inside", "999", "inner")]})
        assert error(wrong) == "unknown_net" and message(wrong).startswith("step 1 of the path:")


class TestTransitOverTheProtocol:

    async def test_the_cabin_is_followed_by_its_nested_id_across_a_move(self):
        harness = Harness(transit)
        await harness.send("load", {"net": "transit"})
        state = result(await harness.send("get_state"))
        bus = state["marking"]["places"]["Depot"]["tokens"][0]
        cabin = bus["nets"][0]["nested_id"]
        firings = []
        while not firings or firings[-1] != "Depart Depot":  # boarding, settling, the doors closing
            lines = await harness.send("fire", {"wait": True})
            firings.append(fired(lines)["transition"])
        assert len(firings) == 14 and "Signal Depot" in firings
        moved = result(await harness.send("get_state", {"nested_id": cabin}))
        in_transit = result(await harness.send("get_place_tokens", {"place": "In Transit"}))["tokens"][0]["id"]
        assert moved["path"] == [step("In Transit", in_transit, "cabin")] and moved["nested_id"] == cabin
        stamp = moved["marking_stamp"]
        assert [(line["params"]["path"], line["params"]["event"]) for line in lines if line.get("method") == "nested"] == [
            ([step("Depot", bus["id"], "cabin")], held_line(stamp - 1, (7, "Depart Depot"))),
            ([step("In Transit", in_transit, "cabin")], held_line(stamp)),
        ], "departing reaches nothing inside the cabin: the cabin is told only who holds it, where its bus stood"
        while fired(lines)["transition"] != "Arrive":  # the ferry's cabin has a turn before it
            lines = await harness.send("fire", {"wait": True})
        assert [(line["params"]["event"]["method"], line["params"]["event"]["params"].get("place"))
                for line in lines if line.get("method") == "nested"][:5] == [
            ("held", None), ("removed", "Doors Closed"), ("added", "Doors Open"), ("added", "Announcements"),
            ("held", None),
        ], "the doors opened, and the announcement, both by the outer transition function at the cabin's ports, while it held the cabin"
        arrived = result(await harness.send("get_state", {"nested_id": cabin}))
        at_central = result(await harness.send("get_place_tokens", {"place": "Central"}))["tokens"][0]["id"]
        assert arrived["path"] == [step("Central", at_central, "cabin")]
        assert result(await harness.send("get_state", {"path": arrived["path"]}))["nested_id"] == cabin
        assert arrived["marking"]["places"]["Announcements"]["count"] == 1
        assert arrived["marking"]["places"]["Doors Closed"]["count"] == 0
        assert result(await harness.send("get_token", {"id": arrived["marking"]["places"]["Doors Open"]["tokens"][0]["id"],
                                                       "nested_id": cabin}))["value"] == "Front"
        assert arrived["transitions"]["Go To Door"]["enabled"] is True

    async def test_firing_over_the_protocol_delivers_every_passenger(self):
        harness = Harness(transit)
        await harness.send("load", {"net": "transit"})
        for _ in range(48):
            assert fired(await harness.send("fire", {"wait": True}))["status"] == "landed"
        arrived = result(await harness.send("get_place_tokens", {"place": "Arrived"}))
        assert arrived["count"] == 7
        for stop in ("Depot", "Central", "Harbour", "Airport"):
            assert result(await harness.send("get_place_tokens", {"place": f"Platform@{stop}"}))["count"] == 0
        assert fired(await harness.send("fire", {"wait": True}))["status"] == "landed", "the vehicles go on round, empty"
