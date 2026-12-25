"""The protocol wording gaps settled in PROTOCOL.md (the decisions A2 to A8) and
the engine's scheduling settings as the runner honours them (the round-robin
tie-break, and the stepping rule of each place that holds nets), driven through
``Owner`` directly. The fold of A1 is pinned in ``tests/test_protocol_transcripts.py``, the
tie-break in ``tests/test_engine_policies.py`` and the stepping rules in
``tests/test_stepping_rules.py``."""

import sys
from pathlib import Path
from typing import Optional

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.token_view_filtering.wildlife import wildlife  # noqa: E402
from examples.tokens_as_nets.transit import transit  # noqa: E402
from petritype import petri_net  # noqa: E402
from petritype.core.net_components import (  # noqa: E402
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
)
from petritype.core.serialisation import JsonForm, Templates  # noqa: E402
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402
from saved_form_helpers import saved_form  # noqa: E402
from tests.protocol_nets.stepping_rules import stepping_rules  # noqa: E402

pytestmark = pytest.mark.asyncio


class Harness:
    """Assigns ids "1", "2", ... and follows every launch the owner hands out, in the
    order handed out, landing each as its wait ends."""

    def __init__(self, *factories):
        self.owner = Owner(Registry.from_factories(factories))
        self.next_id = 0

    async def send(self, method, params=None):
        self.next_id += 1
        out = await self.owner.handle({"id": str(self.next_id), "method": method, "params": params or {}})
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines


def result(lines):
    assert "result" in lines[-1], lines
    return lines[-1]["result"]


def error(lines):
    assert "error" in lines[-1], lines
    return lines[-1]["error"]["code"]


def fired(lines):
    """The one firing that a ``fire`` or ``step`` which waited answered with, its F (§6.3)."""
    [firing] = result(lines)["firings"]
    return firing


def nested_events(lines, method=None):
    """The events inside ``nested`` lines, as ``(nested_id, event)``."""
    return [(line["params"]["nested_id"], line["params"]["event"]) for line in lines
            if line.get("method") == "nested" and (method is None or line["params"]["event"]["method"] == method)]


# --- a net whose outer transition functions reach into crates holding tallies -------------------


def tick(x: int) -> int:
    return x + 1


@Templates.template("Tally")
def build_tally(low: tuple[int, ...] = ()) -> Net:
    """A tally that starts with ``low`` to count. ``Low`` is its port: ``Fill``
    puts there, and the runner injects there when every net around the tally is
    declared exposed."""
    return NetOperations.build([
        Place("Low", int, list(low), port=True),
        Transition("Up", tick, inputs=[Arcs.take("x", "Low")], outputs=[Arcs.output("high", "High")]),
        Place("High", int),
    ])


class Crate(BaseModel):
    label: str
    tally: Net

    def __petritype_nets__(self):
        return {"tally": self.tally}


def fill(crate: Crate) -> Crate:
    """Reach into the crate: its tally gets something to count."""
    NestedNets.put(crate.tally, "Low", [10])
    return crate


def make(label: str) -> Crate:
    return Crate(label=label, tally=build_tally())


@petri_net(name="crates", description="Crates are made, then filled")
def crates(seeded: bool = False, labels: Optional[list[str]] = None, exposed: bool = False) -> Net:
    """Passive places, so the driver never fires a tally: only the outer transition
    functions change one, which is what an ``enabled`` baseline is about. ``Labels`` and
    ``Spare`` are ports, where the runner injects; it injects into a tally only
    when ``exposed`` declares the net exposed, an encapsulated net shielding the nets inside
    it."""
    return NetOperations.build([
        Place("Labels", str, list(labels or []), port=True),
        Place("Spare", Crate, [make("seed")] if seeded else [], nested=True, stepping="passive", port=True),
        Place("Shelf", Crate, nested=True, stepping="passive"),
        Transition("Make", make, inputs=[Arcs.take("label", "Labels")], outputs=[Arcs.output("spare", "Spare")]),
        Transition(
            "Fill", fill,
            inputs=[Arcs.take("crate", "Spare", reaches=("Low",))],
            outputs=[Arcs.output("shelf", "Shelf")],
        ),
    ], exposed=exposed)


async def tally_of(harness, place):
    state = result(await harness.send("get_state"))
    return state["marking"]["places"][place]["tokens"][0]["nets"][0]


# The tally's first change: Up, enabled once Fill has put a token in.
UP = {"Up": {"enabling_degree": 1, "waiting_for_free_token": False, "firable": True, "waiting_for_thread": False}}


class TestEnabledBaselines:
    """A7 (§7.2, §12.3): an inner net's baseline is taken when the runtime first
    knows of it, so the first ``nested`` ``enabled`` reports the first change. Each
    ``fire`` waits, so its answer follows its lines."""

    async def test_a_net_the_factory_seeded_is_known_from_the_load(self):
        harness = Harness(crates)
        lines = await harness.send("load", {"net": "crates", "params": {"seeded": True}})
        assert nested_events(lines) == [], "no enabled for a baseline itself"
        tally = (await tally_of(harness, "Spare"))["nested_id"]
        lines = await harness.send("fire", {"wait": True})  # Fill: the first change the tally sees
        assert fired(lines)["transition"] == "Fill"
        assert [(nid, event["params"]["transitions"]) for nid, event in nested_events(lines, "enabled")] == [
            (tally, UP),
        ]

    async def test_a_net_an_inject_carried_is_known_from_the_inject(self):
        harness = Harness(crates)
        await harness.send("load", {"net": "crates"})
        lines = await harness.send("inject", {"place": "Spare", "token": {
            "label": "i", "tally": saved_form(build_tally(), {})}})
        assert [line.get("method") for line in lines[:-1]] == ["added", "enabled"]
        tally = (await tally_of(harness, "Spare"))["nested_id"]
        lines = await harness.send("fire", {"wait": True})
        assert [(nid, event["params"]["transitions"]) for nid, event in nested_events(lines, "enabled")] == [
            (tally, UP),
        ]

    async def test_a_net_a_firing_produced_is_known_from_its_landing(self):
        harness = Harness(crates)
        await harness.send("load", {"net": "crates", "params": {"labels": ["m"]}})
        lines = await harness.send("fire", {"wait": True})  # Make: a crate with a new tally lands in Spare
        assert fired(lines)["transition"] == "Make" and nested_events(lines) == []
        tally = (await tally_of(harness, "Spare"))["nested_id"]
        lines = await harness.send("fire", {"wait": True})
        assert [(nid, event["params"]["transitions"]) for nid, event in nested_events(lines, "enabled")] == [
            (tally, UP),
        ]

    async def test_reset_retakes_every_baseline(self):
        harness = Harness(crates)
        await harness.send("load", {"net": "crates", "params": {"seeded": True}})
        await harness.send("fire", {"wait": True})
        await harness.send("reset")
        lines = await harness.send("fire", {"wait": True})
        assert [event["params"]["transitions"] for _nid, event in nested_events(lines, "enabled")] == [UP]


class TestInnerInject:
    """A2 (§12.3, §12.5): ``inject`` into an inner net answers with its address. The
    crates are declared exposed: inside an encapsulated net the runner reaches no inner net."""

    async def test_the_result_names_the_inner_net_and_carries_its_stamp(self):
        encapsulated = Harness(crates)
        await encapsulated.send("load", {"net": "crates", "params": {"seeded": True}})
        tally = await tally_of(encapsulated, "Spare")
        assert error(await encapsulated.send("inject", {"place": "Low", "token": 1, "nested_id": tally["nested_id"]})) == (
            "encapsulated_net")
        harness = Harness(crates)
        await harness.send("load", {"net": "crates", "params": {"seeded": True, "exposed": True}})
        tally = await tally_of(harness, "Spare")
        by_id = result(await harness.send("inject", {"place": "Low", "token": 1, "nested_id": tally["nested_id"]}))
        assert by_id == {"status": "injected", "id": by_id["id"], "marking_stamp": 1, "running": False, "running_stamp": 0,
                         "path": tally["path"], "nested_id": tally["nested_id"]}
        by_path = result(await harness.send("inject", {"place": "Low", "token": 2, "path": tally["path"]}))
        assert (by_path["marking_stamp"], by_path["path"], by_path["nested_id"]) == (2, tally["path"], tally["nested_id"])
        outer = result(await harness.send("inject", {"place": "Labels", "token": "x"}))
        assert set(outer) == {"status", "id", "marking_stamp", "running", "running_stamp"}, (
            "the outer net's result names no net"
        )


class TestOuterOnly:
    """A3 (§12.3): ``fire`` and ``step`` act on the outer net only, as ``switch_on`` and
    the rest do."""

    @pytest.mark.parametrize("method", ["fire", "step"])
    async def test_fire_and_step_with_an_address_are_invalid_params(self, method):
        harness = Harness(crates)
        await harness.send("load", {"net": "crates", "params": {"seeded": True}})
        tally = await tally_of(harness, "Spare")
        assert error(await harness.send(method, {"nested_id": tally["nested_id"]})) == "invalid_params"
        assert error(await harness.send(method, {"path": tally["path"]})) == "invalid_params"
        assert error(await harness.send(method, {"path": []})) == "invalid_params", "even the outer net's own path"
        lines = await harness.send(method, {"path": None, "wait": True})
        assert fired(lines)["transition"] == "Fill", "a null path is no path (A5)"


class TestNetParameters:
    """A4 and A8 (§6.4): an undeclared name is ``invalid_params``; a value decodes by
    the declared type, the factory parameter's annotation, else the type of the
    value it was built with."""

    async def test_an_undeclared_name_is_invalid_params(self):
        harness = Harness(transit)
        await harness.send("load", {"net": "transit"})
        assert error(await harness.send("set_param", {"param": "speed", "value": 3})) == "invalid_params"
        assert error(await harness.send("set_param", {"param": "speed", "value": 3, "transition": None})) == "invalid_params"

    async def test_an_annotated_parameter_takes_its_type_in_either_order(self):
        harness = Harness(transit)
        await harness.send("load", {"net": "transit"})
        params = harness.owner._loaded.outer.net.params
        lines = await harness.send("set_param", {"param": "destination", "value": "Airport"})
        assert [line.get("method") for line in lines] == ["param_changed", None] and params["destination"] == "Airport"
        lines = await harness.send("set_param", {"param": "destination", "value": None})
        assert lines[0]["method"] == "param_changed" and params["destination"] is None, "the override cleared"
        assert error(await harness.send("set_param", {"param": "destination", "value": 3})) == "invalid_params"
        assert params["destination"] is None, "refused while null, too"
        await harness.send("set_param", {"param": "destination", "value": "Harbour"})
        assert params["destination"] == "Harbour"
        assert error(await harness.send("set_param", {"param": "destination", "value": True})) == "invalid_params"

    async def test_the_annotation_types_the_load_parameter_too(self):
        harness = Harness(transit)
        await harness.send("load", {"net": "transit", "params": {"destination": "Central"}})
        assert harness.owner._loaded.outer.net.params["destination"] == "Central"
        assert error(await harness.send("load", {"net": "transit", "params": {"destination": 3}})) == "invalid_params"
        assert error(await harness.send("load", {"net": "transit", "params": {"destination": "Nowhere"}})) == "invalid_params"
        described = harness.owner.describe()["nets"][0]["params"]
        assert described == [{"name": "destination", "type_name": "Location | None", "required": False, "default": None}]

    async def test_transit_takes_only_a_stop_of_its_loop_as_a_destination(self):
        """As the Rust library's twin does: a net sent nowhere could not arrive."""
        harness = Harness(transit)
        await harness.send("load", {"net": "transit"})
        params = harness.owner._loaded.outer.net.params
        for stop in ("Depot", "Central", "Harbour", "Airport"):
            assert (await harness.send("set_param", {"param": "destination", "value": stop}))[0]["method"] == "param_changed"
            assert params["destination"] == stop
        for value in ("Nowhere", "airport", "", ["Airport"]):
            assert error(await harness.send("set_param", {"param": "destination", "value": value})) == "invalid_params"
        assert params["destination"] == "Airport", "refused, so it stands"
        bus = JsonForm.encode(harness.owner._loaded.outer.net.place("Depot").tokens[0])
        assert error(await harness.send("inject", {"place": "Depot", "token": {**bus, "destination": "Nowhere"}})) == (
            "invalid_token")
        assert result(await harness.send("inject", {"place": "Depot", "token": {**bus, "destination": "Central"}}))

    async def test_an_unannotated_parameter_keeps_the_json_type_of_its_value(self):
        harness = Harness(wildlife)
        await harness.send("load", {"net": "wildlife"})
        assert result(await harness.send("set_param", {"param": "season", "value": "Autumn"}))
        assert error(await harness.send("set_param", {"param": "season", "value": 3})) == "invalid_params"
        assert result(await harness.send("set_param", {"param": "spread_threshold", "value": 5}))
        assert error(await harness.send("set_param", {"param": "spread_threshold", "value": "5"})) == "invalid_params"


class TestNullIsAbsent:
    """A5 (§2, §13.3): ``null`` for an optional request field counts as absent."""

    async def test_query_and_get_state(self):
        harness = Harness(wildlife)
        # A clock that stands still, so that two states of one net tell one reading.
        await harness.send("load", {"net": "wildlife", "clock": {"kind": "simulated", "start": "2026-12-12T09:00:00Z"}})
        await harness.send("set_filter", {"filter": {"function": "equal", "key": "class", "value": "Bird"}})
        assert result(await harness.send("query", {"filter": None})) == result(await harness.send("query"))
        assert result(await harness.send("query", {"filter": None}))["count"] == 6, "the connection's filter: the birds"
        assert result(await harness.send("get_state", {"token_limit": None})) == result(await harness.send("get_state"))
        assert result(await harness.send("get_place_tokens", {"place": "Forest", "offset": None, "limit": None})) == \
            result(await harness.send("get_place_tokens", {"place": "Forest"}))
        assert result(await harness.send("get_log", {"after": None, "limit": None, "path": None})) == {
            "entries": [], "running": False, "running_stamp": 0,
        }

    async def test_a_null_that_is_a_value_stays_one(self):
        harness = Harness(transit)
        await harness.send("load", {"net": "transit"})
        assert error(await harness.send("inject", {"place": "Arrived", "token": None})) == "invalid_token"
        assert error(await harness.send("inject", {"place": "Arrived"})) == "invalid_params"
        lines = await harness.send("set_param", {"param": "destination", "value": None, "transition": None})
        assert lines[0]["method"] == "param_changed", "a null transition is none: the net's own parameter"
        assert error(await harness.send("get_token", {"id": None})) == "invalid_params", "a required field stays required"


# --- a failing firing under a filter ------------------------------------------------------------


class Job(BaseModel):
    name: str
    kind: str


def explode(job: Job) -> Job:
    raise RuntimeError(f"{job.name} broke")


@petri_net(name="breakage", description="Every job breaks")
def breakage() -> Net:
    return NetOperations.build([
        Place("Red", Job, [Job(name="a", kind="red")], keys=["kind"]),
        Place("Blue", Job, [Job(name="b", kind="blue")], keys=["kind"]),
        Place("Done", Job, keys=["kind"]),
        Transition("Break Red", explode, inputs=[Arcs.take("job", "Red")], outputs=[Arcs.output("done", "Done")]),
        Transition("Break Blue", explode, inputs=[Arcs.take("job", "Blue")], outputs=[Arcs.output("done", "Done")]),
    ])


class TestFailedUnderAFilter:
    """A6 (§13.4): ``failed.put_back`` is projected like ``launched.tokens``."""

    async def test_failed_lists_only_what_launched_showed(self):
        harness = Harness(breakage)
        await harness.send("load", {"net": "breakage"})
        blue_id = result(await harness.send("get_state"))["marking"]["places"]["Blue"]["tokens"][0]["id"]
        await harness.send("set_filter", {"filter": {"function": "equal", "key": "kind", "value": "blue"}})
        lines = await harness.send("fire", {"wait": True})  # Break Red: its job is hidden
        assert [line.get("method", "result") for line in lines] == ["launched", "enabled", "failed", "enabled", "result"]
        assert lines[0]["params"]["tokens"] == [] and lines[2]["params"]["put_back"] == [], "sent, though empty"
        assert result(lines) == {"firings": [{"firing": 1, "transition": "Break Red", "status": "failed",
                                              "kind": "transition_function", "error": "RuntimeError: a broke"}],
                                 "marking_stamp": 2, "running": False, "running_stamp": 0}
        await harness.send("switch_off", {"transition": "Break Red"})
        lines = await harness.send("fire", {"wait": True})  # Break Blue: its job is shown, and comes back
        assert [line.get("method", "result") for line in lines] == ["launched", "enabled", "failed", "enabled", "result"]
        assert lines[0]["params"]["tokens"] == [{"arc": "job", "place": "Blue", "id": blue_id, "does": "take"}]
        failed = lines[2]["params"]
        assert failed["put_back"] == [{"arc": "job", "place": "Blue", "id": blue_id}] and "restored" not in failed
        assert failed["firing"] == 2, "the net's second firing"
        assert "added" not in [line.get("method") for line in lines], "a token put back is not announced again"
        page = result(await harness.send("get_place_tokens", {"place": "Blue"}))
        assert [token["id"] for token in page["tokens"]] == [blue_id]

    async def test_without_a_filter_failed_lists_everything(self):
        harness = Harness(breakage)
        await harness.send("load", {"net": "breakage"})
        lines = await harness.send("fire", {"wait": True})
        launched = next(line["params"] for line in lines if line.get("method") == "launched")
        failed = next(line["params"] for line in lines if line.get("method") == "failed")
        assert len(failed["put_back"]) == 1
        assert failed["put_back"] == [
            {"arc": token["arc"], "place": token["place"], "id": token["id"]} for token in launched["tokens"]
        ]


# --- the scheduling policies, as the runner honours them ----------------------------------------


def passing(x: int) -> int:
    return x


@petri_net(name="turns", description="Three transitions share one input")
def turns(tie_break: str = "round_robin") -> Net:
    nodes = [Place("In", int, list(range(10))), Place("Out", int)]
    for name in ("A", "B", "C"):
        nodes += [
            Transition(name, passing, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        ]
    return NetOperations.build(nodes, tie_break=tie_break)


def keep_time(clock: int) -> int:
    return clock + 1


@petri_net(name="clockwork", description="A clock that always ticks, and crates of tallies")
def clockwork(stepping: str = "inner_first", clock: bool = True) -> Net:
    nodes = [Place("Shelf", Crate, [Crate(label="a", tally=build_tally((1, 2))),
                                            Crate(label="b", tally=build_tally((3, 4)))],
                           nested=True, stepping=stepping)]
    if clock:
        nodes += [
            Place("Clock", int, [0]),
            Transition(
                "Tick", keep_time,
                inputs=[Arcs.take("clock", "Clock")],
                outputs=[Arcs.output("clock", "Clock")],
            ),
        ]
    return NetOperations.build(nodes)


async def fired_in_turn(harness, count):
    """What ``count`` unnamed ``fire`` requests, each waited for, fired: the
    transition, after its crate's token id for an inner one; ``None`` for one that
    fired nothing."""
    story = []
    for _ in range(count):
        answer = result(await harness.send("fire", {"wait": True}))
        if not answer["firings"]:
            story.append(None)
            continue
        [firing] = answer["firings"]
        assert firing["status"] == "landed", firing
        story.append(firing["path"][0]["token"] + " " + firing["transition"] if "path" in firing else firing["transition"])
    return story


async def crates_of(harness):
    shelf = result(await harness.send("get_state"))["marking"]["places"]["Shelf"]["tokens"]
    return tuple(token["id"] for token in shelf)


class TestPoliciesThroughTheRunner:

    async def test_round_robin_and_the_cursor_on_reset_and_load(self):
        harness = Harness(turns)
        await harness.send("load", {"net": "turns"})
        assert await fired_in_turn(harness, 4) == ["A", "B", "C", "A"]
        await harness.send("reset")
        assert await fired_in_turn(harness, 2) == ["A", "B"], "a reset net starts its round afresh"
        await harness.send("load", {"net": "turns"})
        assert await fired_in_turn(harness, 1) == ["A"]
        await harness.send("switch_off", {"transition": "B"})
        assert await fired_in_turn(harness, 3) == ["C", "A", "C"], "a switched-off transition is never a candidate"
        await harness.send("load", {"net": "turns", "params": {"tie_break": "first_declared"}})
        assert await fired_in_turn(harness, 2) == ["A", "A"]


class TestSteppingThroughTheRunner:

    async def test_the_topology_carries_each_place_s_rule(self):
        harness = Harness(clockwork)
        for stepping in ("inner_first", "take_turns", "outer_first", "passive"):
            await harness.send("load", {"net": "clockwork", "params": {"stepping": stepping}})
            places = result(await harness.send("get_state"))["topology"]["places"]
            assert places[0] == {
                "name": "Shelf", "type_name": "Crate", "serializable": True, "nested": True, "stepping": stepping,
            }
            assert "stepping" not in places[1], "a place that holds no nets has no rule"
            tally = result(await harness.send("get_state", {"path": [
                {"place": "Shelf", "token": (await crates_of(harness))[0], "net": "tally"},
            ]}))
            assert all("stepping" not in place for place in tally["topology"]["places"])

    async def test_a_fire_follows_each_rule(self):
        harness = Harness(clockwork)
        expected = {
            "inner_first": lambda a, b: [f"{a} Up", f"{a} Up", f"{b} Up", f"{b} Up", "Tick", "Tick"],
            "take_turns": lambda a, b: ["Tick", f"{a} Up", f"{b} Up", "Tick", f"{a} Up", f"{b} Up", "Tick", "Tick"],
            "outer_first": lambda a, b: ["Tick"] * 4,
            "passive": lambda a, b: ["Tick"] * 4,
        }
        for stepping, story in expected.items():
            await harness.send("load", {"net": "clockwork", "params": {"stepping": stepping}})
            a, b = await crates_of(harness)
            want = story(a, b)
            assert await fired_in_turn(harness, len(want)) == want, stepping
        await harness.send("load", {"net": "clockwork", "params": {"stepping": "passive", "clock": False}})
        assert await fired_in_turn(harness, 1) == [None], "a passive place's nets are never entered"

    async def test_an_outer_first_firing_leaves_the_ring_s_cursor_so_the_round_starts_at_the_net(self):
        harness = Harness(clockwork)
        await harness.send("load", {"net": "clockwork", "params": {"stepping": "outer_first", "clock": False}})
        a, b = await crates_of(harness)
        assert await fired_in_turn(harness, 1) == [f"{a} Up"]
        harness.owner._loaded.outer.net.place_named("Shelf").stepping = "take_turns"
        assert await fired_in_turn(harness, 3) == [f"{a} Up", f"{b} Up", f"{b} Up"]

    @pytest.mark.parametrize("asked", [("step", {}), ("fire", {"transition": "Forward"})], ids=["a step", "a fire by name"])
    async def test_what_a_request_names_leaves_the_turns_where_they_are(self, asked):
        """On the conformance net ``stepping-rules``: only a ``fire`` that names no transition
        takes a turn among the net and the net in its take-turns ``Ring``."""
        harness = Harness(stepping_rules)
        await harness.send("load", {"net": "stepping-rules"})

        async def fires(count: int) -> list[tuple[list[str], str]]:
            entries = [fired(await harness.send("fire", {"wait": True})) for _ in range(count)]
            return [([step["place"] for step in entry.get("path", [])], entry["transition"]) for entry in entries]

        async def forwards() -> None:
            method, params = asked
            entry = fired(await harness.send(method, {**params, "wait": True}))
            assert (entry["transition"], entry["status"]) == ("Forward", "landed") and "path" not in entry

        own, ring = ([], "Forward"), (["Ring"], "Work")
        assert await fires(3) == [(["Early"], "Plan"), (["Early", "Helpers"], "Work"), (["Early", "Helpers"], "Work")]
        await forwards()
        assert await fires(2) == [own, ring], "none had had a turn: the net itself, then the ring's"
        await forwards()
        assert await fires(2) == [ring, (["Late"], "Work")], "Inbox is empty, so the ring's worker, then Late's"

    async def test_a_running_net_follows_each_rule(self):
        harness = Harness(clockwork)
        for stepping, alternate in (("inner_first", False), ("take_turns", True), ("outer_first", False)):
            await harness.send("load", {"net": "clockwork", "params": {"stepping": stepping, "clock": False}})
            lines = await harness.send("start")
            launched = [nid for nid, _event in nested_events(lines, "launched")]
            assert len(launched) == 4 and lines[-1]["method"] == "execution_stopped", stepping
            if alternate:
                assert launched[0] != launched[1] and launched[::2] == [launched[0]] * 2, "in turn"
            else:
                assert launched[0] == launched[1] and launched[2] == launched[3] != launched[0], "one, then the other"
        await harness.send("load", {"net": "clockwork", "params": {"stepping": "passive", "clock": False}})
        lines = await harness.send("start")
        assert nested_events(lines) == [] and lines[-1]["params"]["reason"] == "no_enabled_transitions"
