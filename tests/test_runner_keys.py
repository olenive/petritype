"""The protocol runner over token keys, queries and filters (PROTOCOL.md §13),
driven through ``Owner`` directly: keys on the wire, ``query`` and ``distinct``,
and the connection's projection (``set_filter``): what it lists, what it counts,
and how it reports the tokens it hides."""

import asyncio
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.token_view_filtering.wildlife import wildlife  # noqa: E402
from petritype import petri_net  # noqa: E402
from petritype.core.events import Port  # noqa: E402
from petritype.core.net_components import (  # noqa: E402
    Key,
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402

pytestmark = pytest.mark.asyncio

BIRDS = {"function": "equal", "key": "class", "value": "Bird"}


class Harness:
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


def methods(lines):
    return [line.get("method") or ("result" if "result" in line else "error") for line in lines]


def result(lines):
    assert "result" in lines[-1], lines
    return lines[-1]["result"]


def error(lines):
    assert "error" in lines[-1], lines
    return lines[-1]["error"]["code"]


def fired(lines):
    """The one firing a ``fire`` answered with."""
    [firing] = result(lines)["firings"]
    return firing


async def loaded_wildlife():
    harness = Harness(wildlife)
    await harness.send("load", {"net": "wildlife"})
    return harness


# --- keys on the wire ---------------------------------------------------------------------------


class TestKeysOnTheWire:

    async def test_topology_and_tokens_carry_keys(self):
        harness = await loaded_wildlife()
        state = result(await harness.send("get_state"))
        assert state["topology"]["places"][0] == {
            "name": "Forest", "type_name": "Species", "serializable": True, "port": True,
            "keys": [{"name": "species", "kind": "string"}, {"name": "class", "kind": "string"},
                     {"name": "diet", "kind": "string"}, {"name": "population", "kind": "whole"}],
        }
        robin, fox, deer, woodpecker = state["marking"]["places"]["Forest"]["tokens"]
        assert robin["keys"] == {"species": "Robin", "class": "Bird", "diet": "Insectivore", "population": 120}
        assert fox["keys"] == {"species": "Fox", "class": "Mammal", "diet": "Omnivore", "population": 60}
        assert deer["keys"]["diet"] == "Herbivore" and woodpecker["keys"]["class"] == "Bird"
        assert "matching" not in state["marking"]["places"]["Forest"], "no filter set"
        page = result(await harness.send("get_place_tokens", {"place": "Tundra"}))
        assert [t["keys"]["species"] for t in page["tokens"]] == ["Fox", "Arctic Hare", "Lemming", "Snowy Owl"]

    async def test_a_place_lists_each_key_with_its_kind_in_declared_order(self):
        """§13.1: the kind words are ``string``, ``whole``, ``boolean`` and ``real``, for
        a key by field and by function alike, and a port in its subnet place's
        ``ports`` lists its keys as its own net does."""

        class Seat(BaseModel):
            guest: str
            table: int
            vegetarian: bool
            bill: float

        def table_of(seat: Seat) -> int:
            return seat.table

        def moved(seat: Seat) -> Seat:
            return seat

        @petri_net(name="dinner")
        def dinner():
            seats = Place("Seats", Seat, [Seat(guest="Ada", table=3, vegetarian=True, bill=12.5)],
                          keys=("bill", "table", "vegetarian", "guest"), port=True)
            return NetOperations.build([
                SubnetPlace("Hall", NetOperations.build([seats])),
                Place("Left", Seat, keys={"table": table_of, "guest": Key(lambda seat: seat.guest, kind=str)}),
                Transition("Leave", moved, inputs=[Arcs.take("seat", Port("Hall", "Seats"))],
                           outputs=[Arcs.output("seat", "Left")]),
            ])

        harness = Harness(dinner)
        await harness.send("load", {"net": "dinner"})
        places = result(await harness.send("get_state"))["topology"]["places"]
        assert places[0]["ports"][0]["keys"] == [
            {"name": "bill", "kind": "real"}, {"name": "table", "kind": "whole"},
            {"name": "vegetarian", "kind": "boolean"}, {"name": "guest", "kind": "string"},
        ]
        assert places[1]["keys"] == [{"name": "table", "kind": "whole"}, {"name": "guest", "kind": "string"}]
        inner = result(await harness.send("get_state", {"path": [{"place": "Hall"}]}))["topology"]["places"]
        assert inner[0]["keys"] == places[0]["ports"][0]["keys"]

    async def test_a_place_without_keys_has_none(self):
        def grow(x: int) -> int:
            return x + 1

        @petri_net(name="plain")
        def plain():
            return NetOperations.build([
                Place("In", int, [1]),
                Transition("Grow", grow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
                Place("Out", int),
            ])

        harness = Harness(plain)
        await harness.send("load", {"net": "plain"})
        state = result(await harness.send("get_state"))
        assert "keys" not in state["topology"]["places"][0]
        assert "keys" not in state["marking"]["places"]["In"]["tokens"][0]
        lines = await harness.send("fire", {"wait": True})
        landed = next(line for line in lines if line.get("method") == "landed")
        [produced] = landed["params"]["produced"]
        assert set(produced) == {"arc", "place", "id", "label"}, "no keys, no fill: neither field"
        assert error(await harness.send("set_filter", {"places": ["Nowhere"]})) == "unknown_place"
        await harness.send("set_filter", {"filter": BIRDS})
        state = result(await harness.send("get_state"))
        assert state["marking"]["places"]["Out"] == {"count": 1, "matching": 0, "tokens": []}, \
            "a place without the key keeps no token by it"

    async def test_what_a_firing_produces_carries_keys(self):
        harness = await loaded_wildlife()
        await harness.send("set_param", {"param": "season", "value": "Summer"})  # no migrations
        # Spread Savanna Wetland: half the egrets back, half to the wetland
        lines = await harness.send("fire", {"wait": True})
        assert fired(lines)["transition"] == "Spread Savanna Wetland"
        launched = next(line for line in lines if line.get("method") == "launched")
        [taken] = launched["params"]["tokens"]
        assert (taken["arc"], taken["place"], taken["does"]) == ("species", "Savanna", "take")
        landed = next(line for line in lines if line.get("method") == "landed")
        sent, kept = landed["params"]["produced"]
        assert (sent["arc"], sent["place"], "fill" in sent, sent["keys"]["species"]) == (
            "wetland", "Wetland", False, "Egret",
        )
        assert (kept["arc"], kept["place"], "fill" in kept) == ("species", "Savanna", False)
        assert kept["keys"] == {
            "species": "Egret", "class": "Bird", "diet": "Insectivore", "population": 750,
        }, "the keys of the egret put back: half its population gone"
        assert len({taken["id"], sent["id"], kept["id"]}) == 3, "each egret is a token of its own"


# --- query and distinct --------------------------------------------------------------------------


class TestQueryAndDistinct:

    async def test_query_with_a_filter(self):
        harness = await loaded_wildlife()
        answer = result(await harness.send("query", {"filter": BIRDS}))
        assert answer["count"] == 6
        assert [(m["place"], m["token"]["keys"]["species"]) for m in answer["matches"]] == [
            ("Forest", "Robin"), ("Forest", "Woodpecker"), ("Wetland", "Robin"), ("Wetland", "Heron"),
            ("Savanna", "Egret"), ("Tundra", "Snowy Owl"),
        ]
        assert answer["matches"][0]["json"]["class"] == "Bird" and answer["matches"][0]["json"]["population"] == 120
        assert answer["marking_stamp"] == 0

    async def test_query_restricted_and_capped(self):
        harness = await loaded_wildlife()
        mammals = {"function": "equal", "key": "class", "value": "Mammal"}
        answer = result(await harness.send("query", {"filter": mammals, "places": ["Forest", "Tundra"], "token_limit": 3}))
        assert answer["count"] == 5 and [m["token"]["keys"]["species"] for m in answer["matches"]] == ["Fox", "Deer", "Fox"]
        answer = result(await harness.send("query", {"prefix": "Re"}))
        assert [m["place"] for m in answer["matches"]] == ["Reef"] * 4
        everything = result(await harness.send("query"))
        assert everything["count"] == 20

    async def test_query_without_a_filter_uses_the_connections(self):
        harness = await loaded_wildlife()
        await harness.send("set_filter", {"filter": BIRDS})
        assert result(await harness.send("query"))["count"] == 6
        every = {"function": "present", "key": "class"}
        assert result(await harness.send("query", {"filter": every}))["count"] == 20, "a given filter is used alone"
        assert result(await harness.send("query", {"places": ["Reef"]}))["count"] == 4, "and given places alone"
        assert result(await harness.send("query"))["count"] == 6, "and leaves the connection's as it was"

    async def test_distinct(self):
        harness = await loaded_wildlife()
        assert result(await harness.send("distinct", {"key": "class"})) == {
            "marking_stamp": 0, "running": False, "running_stamp": 0,
            "key": "class", "values": ["Bird", "Mammal", "Fish", "Reptile"],
        }
        assert result(await harness.send("distinct", {"key": "diet", "places": ["Tundra"]}))["values"] == [
            "Omnivore", "Herbivore", "Carnivore",
        ]
        assert result(await harness.send("distinct", {"key": "colour"}))["values"] == []
        assert error(await harness.send("distinct", {"key": "class", "places": ["Nowhere"]})) == "unknown_place"

    @pytest.mark.counts_calls
    async def test_distinct_while_a_transition_function_runs_tells_one_from_true_and_extracts_only_its_key(self):
        gate = asyncio.Event()
        started = asyncio.Event()
        other_calls = 0

        def other_key(_x):
            nonlocal other_calls
            other_calls += 1
            return "x"

        async def slow(x: int) -> int:
            started.set()
            await gate.wait()
            return x

        @petri_net(name="distinct-airborne")
        def distinct_airborne() -> Net:
            return NetOperations.build([
                Place("Work", int, [99]),
                Place("Done", int),
                # A key has one kind: the whole numbers and the flags are two places' keys.
                Place("Vals", object, [1, 0, 1], keys={"v": Key(lambda x: x, int), "other": Key(other_key, str)}),
                Place("Flags", object, [True, False, True], keys={"v": Key(lambda x: x, bool)}),
                Transition("Run", slow, inputs=[Arcs.take("x", "Work")], outputs=[Arcs.output("done", "Done")]),
            ])

        owner = Owner(Registry.from_factories([distinct_airborne]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "distinct-airborne"}})
        fire_out = await owner.handle({"id": "2", "method": "fire", "params": {}})
        [launch] = fire_out.launches
        task = asyncio.create_task(launch.coroutine)
        await started.wait()

        other_calls = 0
        distinct_out = await owner.handle({"id": "3", "method": "distinct", "params": {"key": "v"}})
        values = distinct_out.lines[-1]["result"]["values"]
        assert [(type(v), v) for v in values] == [(int, 1), (int, 0), (bool, True), (bool, False)]
        assert other_calls == 0

        gate.set()
        landing = await task
        await owner.completed(landing)

    @pytest.mark.parametrize("method", ["query", "set_filter"])
    @pytest.mark.parametrize("params, says", [
        ({"filter": []}, "an object"),
        ({"filter": {"colour": "red"}}, 'no "function"'),
        ({"filter": {"function": 3}}, "its name, a string"),
        ({"filter": {"function": "even_zone"}}, "no standard filter is named 'even_zone'"),
        ({"filter": {"function": "equal", "key": "class"}}, "a value or a parameter, exactly one"),
        ({"filter": {"function": "equal", "key": "class", "value": "Bird", "parameter": "season"}}, "exactly one"),
        ({"filter": {"function": "equal", "key": "class", "value": "Bird", "over": "all"}}, "has no over"),
        ({"filter": {"function": "equal", "value": "Bird"}}, "needs its key"),
        ({"filter": {"function": "absent", "key": "class", "value": "Bird"}}, "has no value"),
        ({"filter": {"function": "one_of", "key": "class", "values": []}}, "has no values"),
        ({"filter": {"function": "one_of", "key": "class", "values": "Bird"}}, "are a list"),
        ({"filter": {"function": "all_of", "filters": []}}, "joins no filters"),
        ({"filter": {"function": "all_of", "filters": [{"function": "nope"}]}}, "no standard filter"),
        ({"filter": {"function": "equal", "key": "class", "value": 1.5}}, "with 1.5, a number with a fraction"),
        ({"filter": {"function": "equal", "key": "class", "value": True}}, "with True, true or false"),
        ({"filter": {"function": "equal", "key": "class", "parameter": "nope"}}, "which the net does not have"),
        ({"filter": {"function": "equal", "key": "class", "parameter": "spread_threshold"}}, "which is 200"),
        ({"prefix": 3}, '"prefix" is a string'),
        ({"places": "Forest"}, '"places" is a list'),
    ])
    async def test_bad_filters_are_invalid_params(self, method, params, says):
        harness = await loaded_wildlife()
        (line,) = await harness.send(method, params)
        assert line["error"]["code"] == "invalid_params" and says in line["error"]["message"], line

    async def test_a_place_the_query_does_not_cover_or_name_the_key_of_is_not_asked(self):
        harness = await loaded_wildlife()
        mismatched = {"function": "less_than", "key": "class", "value": 3}
        assert error(await harness.send("query", {"filter": mismatched})) == "invalid_params"
        assert error(await harness.send("query", {"places": ["Nowhere"]})) == "unknown_place"
        unknown_key = {"function": "less_than", "key": "colour", "value": 3}
        assert result(await harness.send("query", {"filter": unknown_key}))["count"] == 0, "no place declares it"

    async def test_a_parameter_is_read_as_it_stands(self):
        harness = await loaded_wildlife()
        await harness.send("set_param", {"param": "season", "value": "Bird"})
        answer = result(await harness.send("query", {"filter": {"function": "equal", "key": "class", "parameter": "season"}}))
        assert answer["count"] == 6


# --- the connection's projection -----------------------------------------------------------------


class TestProjection:

    async def test_reads_list_only_matching_tokens_and_count_both(self):
        harness = await loaded_wildlife()
        assert result(await harness.send("set_filter", {"filter": BIRDS})) == {
            "marking_stamp": 0, "running": False, "running_stamp": 0,
        }
        state = result(await harness.send("get_state"))
        forest = state["marking"]["places"]["Forest"]
        assert (forest["count"], forest["matching"]) == (4, 2)
        assert [t["keys"]["species"] for t in forest["tokens"]] == ["Robin", "Woodpecker"]
        assert state["marking"]["places"]["Reef"] == {"count": 4, "matching": 0, "tokens": []}
        page = result(await harness.send("get_place_tokens", {"place": "Wetland", "limit": 1}))
        assert (page["count"], page["matching"], page["has_more"]) == (4, 2, True)
        page = result(await harness.send("get_place_tokens", {"place": "Wetland", "offset": 1, "limit": 1}))
        assert [t["keys"]["species"] for t in page["tokens"]] == ["Heron"] and page["has_more"] is False
        all_forest = result(await harness.send("set_filter")) and result(await harness.send("get_state"))
        fox_id = all_forest["marking"]["places"]["Forest"]["tokens"][1]["id"]
        await harness.send("set_filter", {"filter": BIRDS})
        assert error(await harness.send("get_token", {"id": fox_id})) == "unknown_token", "a hidden token is not shown"
        robin_id = forest["tokens"][0]["id"]
        assert result(await harness.send("get_token", {"id": robin_id}))["value"]["name"] == "Robin"
        await harness.send("set_filter")
        assert "matching" not in result(await harness.send("get_state"))["marking"]["places"]["Forest"]

    async def test_hidden_stands_in_for_added_and_removed_of_hidden_tokens(self):
        harness = await loaded_wildlife()
        await harness.send("set_filter", {"filter": BIRDS})
        gecko = {"name": "Gecko", "class": "Reptile", "diet": "Insectivore", "population": 5}
        lines = await harness.send("inject", {"place": "Forest", "token": gecko})
        assert methods(lines) == ["hidden", "result"]
        assert lines[0]["params"] == {"kind": "added", "place": "Forest", "marking_stamp": 1, "running": False, "running_stamp": 0}
        owl = {"name": "Owl", "class": "Bird", "diet": "Carnivore", "population": 5}
        lines = await harness.send("inject", {"place": "Forest", "token": owl})
        assert methods(lines) == ["added", "result"]
        assert lines[0]["params"]["keys"]["species"] == "Owl"
        assert lines[0]["params"]["marking_stamp"] == 2, "hidden moved the stamp too"
        state = result(await harness.send("get_state"))
        assert (state["marking"]["places"]["Forest"]["count"], state["marking"]["places"]["Forest"]["matching"]) == (6, 3)

    async def test_a_firing_lists_only_matching_tokens(self):
        harness = await loaded_wildlife()  # autumn by default
        await harness.send("set_filter", {"filter": BIRDS})
        lines = await harness.send("fire", {"wait": True})  # Migrate: a keyed take of the robin alone
        assert fired(lines)["transition"] == "Migrate Forest Wetland"
        launched = lines[0]["params"]
        assert [token["place"] for token in launched["tokens"]] == ["Forest"], "only the robin"
        landed = next(line for line in lines if line.get("method") == "landed")["params"]
        assert [(entry["place"], entry["keys"]["species"]) for entry in landed["produced"]] == [("Migrating", "Robin")]
        for migration in ("Migrate Forest Wetland", "Migrate Tundra Wetland"):
            await harness.send("switch_off", {"transition": migration})
        lines = await harness.send("fire", {"wait": True})  # Settle
        landed = next(line for line in lines if line.get("method") == "landed")["params"]
        assert [(entry["place"], entry["keys"]["species"]) for entry in landed["produced"]] == [("Wetland", "Robin")]
        state = result(await harness.send("get_state"))
        assert (state["marking"]["places"]["Forest"]["count"], state["marking"]["places"]["Forest"]["matching"]) == (3, 1)
        assert state["marking"]["places"]["Wetland"]["matching"] == 3

    async def test_a_token_taken_and_put_back_is_listed_only_in_the_filter(self):
        harness = await loaded_wildlife()
        await harness.send("set_param", {"param": "season", "value": "Summer"})  # no migrations
        mammals = {"function": "equal", "key": "class", "value": "Mammal"}
        await harness.send("set_filter", {"filter": mammals})
        lines = await harness.send("fire", {"wait": True})  # Spread Savanna Wetland: the egret is a bird, hidden
        assert fired(lines)["transition"] == "Spread Savanna Wetland"
        assert not [line for line in lines if line.get("method") in ("mutated", "hidden", "added", "removed")]
        assert next(line for line in lines if line.get("method") == "launched")["params"]["tokens"] == []
        landed = next(line for line in lines if line.get("method") == "landed")["params"]
        assert landed["produced"] == [], "the egret put back and the one sent on are hidden too"
        # A token that comes to match is reported as added, one that stops matching as removed,
        # whatever moved it: here the filter names a net parameter, and the parameter changes.
        await harness.send("set_filter", {"filter": {"function": "equal", "key": "species", "parameter": "season"}})
        lines = await harness.send("set_param", {"param": "season", "value": "Robin"})
        assert methods(lines) == ["param_changed", "added", "added", "result"], "both robins come into view"
        assert {line["params"]["place"] for line in lines[1:3]} == {"Forest", "Wetland"}
        lines = await harness.send("set_param", {"param": "season", "value": "Deer"})
        assert [(line.get("method"), line.get("params", {}).get("place")) for line in lines[1:-1]] == [
            ("removed", "Forest"), ("removed", "Wetland"), ("added", "Forest"),
        ], "the robins leave, the deer comes"
        deer = lines[3]["params"]["id"]
        await harness.send("switch_off", {"transition": "Spread Savanna Wetland"})
        # Decline Forest takes the deer, in view, and puts a new one back
        lines = await harness.send("fire", {"wait": True})
        assert fired(lines)["transition"] == "Decline Forest"
        assert not [line for line in lines if line.get("method") in ("mutated", "hidden", "added", "removed")]
        assert next(line for line in lines if line.get("method") == "launched")["params"]["tokens"] == [
            {"arc": "species", "place": "Forest", "id": deer, "does": "take"},
        ]
        landed = next(line for line in lines if line.get("method") == "landed")["params"]
        [produced] = landed["produced"]
        declined = produced["id"]
        assert (produced["place"], produced["keys"]["species"], produced["keys"]["population"]) == (
            "Forest", "Deer", 150,
        ) and declined != deer
        lines = await harness.send("set_param", {"param": "season", "value": "Owl"})
        assert methods(lines) == ["param_changed", "removed", "result"], "and leaves it"
        assert lines[1]["params"]["id"] == declined
        lines = await harness.send("fire", {"wait": True})  # Decline again: the deer is hidden now
        assert fired(lines)["transition"] == "Decline Forest"
        assert not [line for line in lines if line.get("method") in ("mutated", "hidden", "added", "removed")]
        assert next(line for line in lines if line.get("method") == "launched")["params"]["tokens"] == []
        assert next(line for line in lines if line.get("method") == "landed")["params"]["produced"] == []

    async def test_a_filter_on_an_inner_net_is_per_net(self):
        from examples.tokens_as_nets.transit import transit
        harness = Harness(transit)
        await harness.send("load", {"net": "transit"})
        state = result(await harness.send("get_state"))
        cabin = state["marking"]["places"]["Depot"]["tokens"][0]["nets"][0]["nested_id"]
        await harness.send("set_filter", {"places": ["Seats"], "nested_id": cabin})
        inner = result(await harness.send("get_state", {"nested_id": cabin}))
        assert inner["marking"]["places"]["Door"]["matching"] == 0
        outer = result(await harness.send("get_state"))
        assert "matching" not in outer["marking"]["places"]["Depot"], "the outer net is unfiltered"
        # Board Depot puts Ada at the cabin's door, hidden by its filter
        lines = await harness.send("fire", {"wait": True})
        inner_lines = [line["params"]["event"] for line in lines if line.get("method") == "nested"]
        assert inner_lines[0]["method"] == "held", "the bus taken, its cabin is told who holds it"
        assert inner_lines[1]["method"] == "hidden" and inner_lines[1]["params"]["kind"] == "added"
