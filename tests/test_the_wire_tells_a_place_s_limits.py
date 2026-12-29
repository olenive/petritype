"""The wire tells a place's limits (PROTOCOL.md §3, §5.1, §5.2, §5.3, §6.4, §6.6, §7.1,
§7.2, §12.7).

A topology place carries its ``capacity`` and its ``minimum``; an output arc how many
tokens it carries and what it passes on; a reach entry what it declares. A place with
a capacity tells in its marking the tokens ``out`` and the room ``coming``. A firing
reserved or in flight tells the room it reserved (``room_reserved``) and what its
arcs that take all left behind (``left_behind``), in its state entry and in its
``reserved`` or ``launched``. A transition that a limit alone holds back says so
(``held_back``), in its state and in ``enabled``. A write that would break a limit is
refused ``place_full`` or ``below_minimum``. A net without limits pays nothing.
"""

import asyncio
import re

import pytest
from pydantic import BaseModel, ValidationError

from petritype import (
    Arcs, ControlSpec, Results, HeldBack, NestedNets, Net, NetOperations, PassOn, Place, PlaceLimits, SubnetPlace,
    Transition, TransitionStatuses, UnknownTransitionError, petri_net,
)
from petritype.core.events import CarriedPlace, PathStep, Port
from petritype.runner import protocol as wire
from petritype.runner.translate import Topologies
from petritype.runtime import Extend, SetTokens
from tests.test_runner_owner import Harness, methods, result
from tests.firing_helpers import HeldStarts



def error(lines) -> dict:
    assert lines and "error" in lines[-1], lines
    return lines[-1]["error"]


def told(lines, method):
    return [line["params"] for line in lines if line.get("method") == method]


def one(x: int) -> PassOn[int]:
    return PassOn(x)


def each(items: list[int]) -> list[PassOn[int]]:
    return [PassOn(item) for item in items]


def pair(xs: list[int]):
    """No return annotation: what the arc declares is not checked against one."""
    return xs


def maybe(x: int) -> None:
    return None


# --- the nets ------------------------------------------------------------------------------------


def build_pantry(**settings) -> Net:
    """``Stack`` takes all of ``Stock`` (minimum 2) into ``Shelf`` (capacity 3), and
    ``Tip`` all of ``Bucket`` into ``Pail`` (capacity 2), each waiting for its launch;
    ``Pour`` takes one of ``Jug`` into ``Cup`` (capacity 2), waiting for its launch,
    three at a time; ``Spill`` takes one of ``Cup`` into ``Floor``. The transition
    functions of ``Pour`` and ``Spill`` run on a thread, so that a firing of either
    can be kept in flight."""
    return NetOperations.build([
        Place("Stock", int, [1, 2, 3, 4, 5], minimum=2),
        Place("Shelf", int, capacity=3),
        Place("Bucket", int, [20, 21, 22]),
        Place("Pail", int, capacity=2),
        Place("Jug", int, [10, 11, 12]),
        Place("Cup", int, capacity=2),
        Place("Floor", int),
        Transition("Stack", each, inputs=[Arcs.take("items", "Stock", list_of="all", at_least=1)],
                   outputs=[Arcs.output("shelf", "Shelf", passes_on="items")], waits_for_launch=True, inline=True,
                   auto_concurrency=2),
        Transition("Tip", each, inputs=[Arcs.take("items", "Bucket", list_of="all", at_least=1)],
                   outputs=[Arcs.output("pail", "Pail", passes_on="items")], waits_for_launch=True, inline=True,
                   auto_concurrency=2),
        Transition("Pour", one, inputs=[Arcs.take("x", "Jug")], outputs=[Arcs.output("cup", "Cup", passes_on="x")],
                   waits_for_launch=True, auto_concurrency=3),
        Transition("Spill", one, inputs=[Arcs.take("x", "Cup")], outputs=[Arcs.output("floor", "Floor", passes_on="x")]),
    ], **settings)


@petri_net(name="pantry", controls={
    "clear": ControlSpec("Stock", "button", "Clear", lambda value: SetTokens(place="Stock", tokens=[])),
    "top_up": ControlSpec("Cup", "button", "Top up", lambda value: Extend(place="Cup", tokens=[7, 8, 9])),
})
def pantry() -> Net:
    return build_pantry(exposed=True)


@petri_net(name="closed-pantry")
def closed_pantry() -> Net:
    return build_pantry()


def build_garage() -> Net:
    """A subnet ``Garage`` whose port ``Bay`` has a capacity of 2; ``Park`` moves a car
    from ``Lot`` into it, waiting for its launch, and ``Maybe`` may put one there."""
    return NetOperations.build([
        Place("Lot", int, [1, 2, 3]),
        SubnetPlace("Garage", NetOperations.build([
            Place("Bay", int, port=True, capacity=2, minimum=1),
            Place("Road", int),
            Transition("Leave", one, inputs=[Arcs.take("x", "Bay")], outputs=[Arcs.output("road", "Road", passes_on="x")],
                       inline=True),
        ])),
        Transition("Park", one, inputs=[Arcs.take("x", "Lot")],
                   outputs=[Arcs.output("bay", Port("Garage", "Bay"), passes_on="x")], waits_for_launch=True, inline=True),
        Transition("Maybe", maybe, inputs=[Arcs.take("x", "Lot")],
                   outputs=[Arcs.output("bay", Port("Garage", "Bay"), at_least=0, at_most=1)],
                   waits_for_launch=True, inline=True),
    ], exposed=True)


@petri_net(name="garage")
def garage() -> Net:
    return build_garage()


@petri_net(name="plain")
def plain() -> Net:
    """No place declares a limit."""
    return NetOperations.build([
        Place("In", int, [1, 2]),
        Place("Out", int),
        Transition("Move", one, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out", passes_on="x")],
                   inline=True),
    ], exposed=True)


async def loaded(net: str) -> Harness:
    from tests.protocol_nets.trays import trays

    h = Harness(pantry, closed_pantry, garage, plain, trays)
    await h.loaded(net)
    return h


def arcs_of(net: Net) -> list[dict]:
    return Topologies.of(net).wire()["arcs"]


# --- the topology --------------------------------------------------------------------------------


class TestTheTopology:

    @pytest.mark.asyncio
    async def test_a_place_carries_its_capacity_and_a_minimum_above_0_and_a_port_entry_likewise(self):
        h = await loaded("garage")
        state = result(await h.send("get_state"))
        lot, subnet = state["topology"]["places"]
        assert "capacity" not in lot and "minimum" not in lot
        assert subnet["ports"] == [
            {"name": "Bay", "type_name": "int", "serializable": True, "capacity": 2, "minimum": 1},
        ]
        own = result(await h.send("get_state", {"path": [{"place": "Garage"}]}))["topology"]["places"]
        assert own[0] == {
            "name": "Bay", "type_name": "int", "serializable": True, "port": True, "capacity": 2, "minimum": 1,
        }
        assert "capacity" not in own[1] and "minimum" not in own[1]

    def test_a_minimum_of_0_is_not_written(self):
        [place] = Topologies.of(NetOperations.build([Place("P", int, capacity=4, minimum=0)])).wire()["places"]
        assert place == {"name": "P", "type_name": "int", "serializable": True, "capacity": 4}

    @pytest.mark.parametrize("declared, written", [
        ({}, {"count": 1}),
        ({"count": 3}, {"count": 3}),
        ({"count": Arcs.as_many_as("xs")}, {"count": {"as_many_as": "xs"}}),
        ({"at_least": 0, "at_most": 1}, {"at_least": 0, "at_most": 1}),
        ({"at_most": 4}, {"at_least": 0, "at_most": 4}),
        ({"at_least": 1, "at_most": "any"}, {"at_least": 1, "at_most": "any"}),
        ({"at_most": Arcs.as_many_as("xs")}, {"at_least": 0, "at_most": {"as_many_as": "xs"}}),
        ({"passes_on": "xs"}, {"count": {"as_many_as": "xs"}, "passes_on": "xs"}),
        ({"passes_on": "xs", "at_least": 1}, {"at_least": 1, "at_most": {"as_many_as": "xs"}, "passes_on": "xs"}),
        ({"passes_on": "xs", "at_most": 2}, {"at_least": 0, "at_most": 2, "passes_on": "xs"}),
    ], ids=["nothing", "count", "as many as", "range", "most alone", "any", "most as many as", "passes on",
            "passes on from a least", "passes on to a most"])
    def test_an_output_arc_carries_its_count_or_its_range_and_what_it_passes_on(self, declared, written):
        net = NetOperations.build([
            Place("In", int, [1, 2]), Place("Out", int),
            Transition("T", pair, inputs=[Arcs.take("xs", "In", list_of=2)],
                       outputs=[Arcs.output("out", "Out", **declared)]),
        ])
        [_, out] = arcs_of(net)
        assert out == {"name": "out", "place": "Out", "transition": "T", "direction": "out", **written}
        assert wire.Arc.model_validate(out).wire() == out, "read back as written"

    @pytest.mark.parametrize("entry, written", [
        ("Orders In", {"place": "Orders In"}),
        (Arcs.reach("Orders In", count=2), {"place": "Orders In", "count": 2}),
        (Arcs.reach("Orders In", at_least=0, at_most=4), {"place": "Orders In", "at_least": 0, "at_most": 4}),
        (Arcs.reach("Orders In", removes_at_most="any"),
         {"place": "Orders In", "removes_at_least": 0, "removes_at_most": "any"}),
        (Arcs.reach("Orders In", at_least=2), {"place": "Orders In", "at_least": 2, "at_most": "any"}),
        (Arcs.reach("Orders In", passes_on="order"),
         {"place": "Orders In", "count": {"as_many_as": "order"}, "passes_on": "order"}),
        (Arcs.reach("Orders In", at_most=Arcs.as_many_as("order")),
         {"place": "Orders In", "at_least": 0, "at_most": {"as_many_as": "order"}}),
    ], ids=["a name", "a count", "a range", "puts none", "a least alone", "passes on", "as many as"])
    def test_a_reach_entry_carries_what_it_declares(self, entry, written):
        net = NetOperations.build([
            Place("Orders", str), Place("Field", Net, nested=True),
            Transition("Hand Over", lambda order, unit: PassOn(unit),
                       inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Field", reaches=[entry, "Shots Out"])],
                       outputs=[Arcs.output("unit", "Field", passes_on="unit")]),
        ])
        unit_arc = arcs_of(net)[1]
        assert unit_arc["reaches"] == [written, {"place": "Shots Out"}], "in the order declared"
        assert wire.Arc.model_validate(unit_arc).wire() == unit_arc


class TestAReaderOfTheTopology:

    BASE = {"name": "out", "place": "Out", "transition": "T", "direction": "out"}

    @pytest.mark.parametrize("members", [
        {},
        {"count": 1, "at_least": 0, "at_most": 1},
        {"at_least": 0},
        {"at_most": 2},
        {"count": "all"},
        {"count": 0},
        {"at_least": 0, "at_most": 0},
        {"at_least": 2, "at_most": 1},
        {"at_least": 0, "at_most": "many"},
        {"count": {"as_many_as": "xs", "and": 1}},
        {"count": {"as_many_as": 2}},
        {"count": [1]},
        {"count": 1, "passes_on": 3},
    ], ids=["neither form", "both forms", "a least alone", "a most alone", "all", "none", "a most of 0",
            "a least above its most", "another word", "another object", "a number for a name", "a list",
            "a number for a name passed on"])
    def test_refuses_an_output_arc_whose_number_is_of_no_form(self, members):
        with pytest.raises(ValidationError):
            wire.Arc.model_validate({**self.BASE, **members})

    @pytest.mark.parametrize("does, said", [
        ("inhibit", "input arc 'out' inhibits and has count .*; an inhibitor arc's count is a number$"),
        ("glance", "input arc 'out' has count .*; an input arc's count is a number$"),
    ], ids=["an inhibitor arc", "an arc of a kind this version does not know"])
    @pytest.mark.parametrize("count", [{"as_many_as": "x"}, "all"], ids=["as many as", "all"])
    def test_refuses_an_input_arc_whose_count_is_no_number_of_tokens(self, does, said, count):
        with pytest.raises(ValidationError) as refused:
            wire.Arc.model_validate({**self.BASE, "direction": "in", "does": does, "count": count})
        assert re.search(said, refused.value.errors()[0]["msg"])

    def test_keeps_a_number_as_the_count_of_an_arc_of_a_kind_this_version_does_not_know(self):
        arc = wire.Arc.model_validate({**self.BASE, "direction": "in", "does": "glance", "count": 2})
        assert (arc.does, arc.count) == ("glance", 2)

    @pytest.mark.parametrize("entry", [
        "Orders In", {"count": 1}, {"place": "Orders In", "count": 1, "at_least": 0, "at_most": 1},
        {"place": "Orders In", "at_least": 0}, {"place": "Orders In", "count": 0}, {"place": "Orders In", "at_most": -1},
        {"place": "Orders In", "at_most": "lots"}, {"place": "Orders In", "at_least": 0, "at_most": 0},
        {"place": "Orders In", "removes": 0}, {"place": "Orders In", "removes": 1, "removes_at_most": 1},
        {"place": "Orders In", "removes_at_least": 0}, {"place": "Orders In", "removes_at_most": "any"},
        {"place": "Orders In", "removes_at_least": 0, "removes_at_most": 0},
        {"place": "Orders In", "removes_at_least": 2, "removes_at_most": 1},
        {"place": "Orders In", "removes": {"as_many_as": "order"}},
        {"place": "Orders In", "removes_at_least": 0, "removes_at_most": "lots"},
    ], ids=["a bare name", "no place", "both forms", "a least alone", "a count of 0", "a most below 0", "another word",
            "a most of 0 put", "removes 0", "removes and a range", "a removal's least alone",
            "a removal's most alone", "a removal's most of 0", "a removal's least above its most",
            "a removal as many as", "a removal's other word"])
    def test_refuses_a_reach_entry_that_is_no_such_object(self, entry):
        with pytest.raises(ValidationError):
            wire.Arc.model_validate({
                "name": "unit", "place": "Field", "transition": "T", "direction": "in", "does": "take",
                "reaches": [entry],
            })


class TestAReaderOfALimit:

    def test_keeps_a_limit_it_does_not_know_as_it_came_in_left_behind_and_held_back(self):
        """As a reader keeps a ``does`` it does not know (§5.1), it keeps a ``limit`` it
        does not know and reads the rest (§5.2, §7.1, §7.2)."""
        left = {"arc": "items", "left": 2, "place": "Shelf", "limit": "deadline"}
        firing = {"firing": 1, "reserved_at": "2026-12-12T09:00:00.000Z", "tokens": [], "left_behind": [left]}
        assert wire.FiringReserved.model_validate(firing).wire() == firing
        notice = {"marking_stamp": 3, "running": False, "running_stamp": 0, "transition": "Stack", **firing}
        assert wire.Reserved.model_validate(notice).wire() == notice
        held = {"limit": "deadline", "arc": "shelf", "place": "Shelf", "nested_id": "4"}
        entry = {
            "enabling_degree": 0, "waiting_for_free_token": False, "firable": False, "waiting_for_thread": False,
            "held_back": held,
        }
        assert wire.EnablingEntry.model_validate(entry).wire() == entry


# --- what a place holds, what a firing holds, why a transition is held back ----------------------


class TestTheState:

    @pytest.mark.asyncio
    async def test_a_place_with_a_capacity_tells_out_and_coming_and_no_other_place_does(self, monkeypatch):
        h = await loaded("pantry")
        places = result(await h.send("get_state"))["marking"]["places"]
        assert places["Cup"] == {"count": 0, "out": 0, "coming": 0, "tokens": []}, "0 included"
        assert "out" not in places["Stock"] and "coming" not in places["Stock"], "a minimum alone tells neither"
        await h.send("fire", {"transition": "Pour"})
        await h.send("fire", {"transition": "Pour"})
        cup = result(await h.send("get_state"))["marking"]["places"]["Cup"]
        assert (cup["count"], cup["out"], cup["coming"]) == (0, 0, 2)
        await h.send("launch", {"transition": "Pour", "wait": True})
        starts = HeldStarts(monkeypatch)
        await h.send("fire", {"transition": "Spill"}, land=False)
        cup = result(await h.send("get_state"))["marking"]["places"]["Cup"]
        assert (cup["count"], cup["out"], cup["coming"]) == (0, 1, 1), "one taken out, one coming"
        starts.open.set()
        await h.land()
        cup = result(await h.send("get_state"))["marking"]["places"]["Cup"]
        assert (cup["count"], cup["out"], cup["coming"]) == (0, 0, 1), "the room it held freed as it landed"

    @pytest.mark.asyncio
    async def test_a_reservation_holds_its_room_and_tells_it_and_the_second_is_held_back_by_it(self, monkeypatch):
        h = await loaded("pantry")
        first, second = (await h.send("fire", {"transition": "Pour"}), await h.send("fire", {"transition": "Pour"}))
        [reserved] = told(first, "reserved")
        assert reserved["room_reserved"] == [{"place": "Cup", "room": 1}] and "left_behind" not in reserved
        assert told(second, "reserved")[0]["room_reserved"] == [{"place": "Cup", "room": 1}]
        [held] = told(second, "enabled")
        assert held["transitions"]["Pour"]["held_back"] == {"limit": "room", "arc": "cup", "place": "Cup"}
        state = result(await h.send("get_state"))
        pour = state["transitions"]["Pour"]
        assert [entry["room_reserved"] for entry in pour["reserved"]] == [[{"place": "Cup", "room": 1}]] * 2
        assert pour["held_back"] == {"limit": "room", "arc": "cup", "place": "Cup"}
        assert pour["enabled"] is False and pour["switched_on"] is True
        refused = error(await h.send("fire", {"transition": "Pour"}))
        assert refused["code"] == "not_enabled" and "no room in place 'Cup'" in refused["message"]
        starts = HeldStarts(monkeypatch)
        launched = await h.send("launch", {"transition": "Pour"}, land=False)
        [entry] = told(launched, "launched")
        assert "tokens" not in entry and "room_reserved" not in entry and "left_behind" not in entry, (
            "a reservation's launch tells neither: its reserved did"
        )
        flying = result(await h.send("get_state"))["transitions"]["Pour"]["in_flight"]
        assert flying[0]["room_reserved"] == [{"place": "Cup", "room": 1}], "held from its reservation on"
        starts.open.set()
        await h.land()

    @pytest.mark.asyncio
    async def test_an_arc_that_takes_all_tells_what_it_left_for_a_minimum_and_then_is_held_back_by_it(self):
        h = await loaded("pantry")
        lines = await h.send("fire", {"transition": "Stack"})
        [reserved] = told(lines, "reserved")
        assert [token["id"] for token in reserved["tokens"]] == ["1", "2", "3"], "the oldest, above the minimum"
        assert reserved["left_behind"] == [{"arc": "items", "left": 2, "place": "Stock", "limit": "minimum"}]
        assert reserved["room_reserved"] == [{"place": "Shelf", "room": 3}]
        stack = result(await h.send("get_state"))["transitions"]["Stack"]
        assert stack["reserved"][0]["left_behind"] == reserved["left_behind"]
        assert stack["held_back"] == {"limit": "minimum", "arc": "items", "place": "Stock"}
        refused = error(await h.send("fire", {"transition": "Stack"}))
        assert refused["code"] == "not_enabled" and "place 'Stock' keeps 2" in refused["message"]

    @pytest.mark.asyncio
    async def test_an_arc_that_takes_all_into_a_place_with_a_capacity_fills_it_and_tells_what_it_left(self):
        h = await loaded("pantry")
        lines = await h.send("fire", {"transition": "Tip"})
        [reserved] = told(lines, "reserved")
        assert [token["id"] for token in reserved["tokens"]] == ["6", "7"], "the oldest two of three"
        assert reserved["left_behind"] == [{"arc": "items", "left": 1, "place": "Pail", "limit": "room"}]
        assert reserved["room_reserved"] == [{"place": "Pail", "room": 2}]
        await h.send("launch", {"transition": "Tip", "wait": True})
        tip = result(await h.send("get_state"))["transitions"]["Tip"]
        assert tip["held_back"] == {"limit": "room", "arc": "pail", "place": "Pail"}

    @pytest.mark.asyncio
    async def test_held_back_is_told_only_where_a_limit_alone_holds_the_transition_back(self):
        h = await loaded("pantry")
        await h.send("fire", {"transition": "Pour"})
        await h.send("fire", {"transition": "Pour"})
        lines = await h.send("switch_off", {"transition": "Pour"})
        [entry] = [each["transitions"]["Pour"] for each in told(lines, "enabled")]
        assert "held_back" not in entry, "switched off holds it back too: a change of held_back alone is told"
        assert "held_back" not in result(await h.send("get_state"))["transitions"]["Pour"]
        lines = await h.send("switch_on", {"transition": "Pour"})
        [entry] = [each["transitions"]["Pour"] for each in told(lines, "enabled")]
        assert entry["held_back"] == {"limit": "room", "arc": "cup", "place": "Cup"}

    @pytest.mark.asyncio
    async def test_a_room_held_at_a_port_is_a_change_of_the_port_in_both_nets_and_tells_the_same_numbers(self):
        h = await loaded("garage")
        state = result(await h.send("get_state"))
        lines = await h.send("fire", {"transition": "Maybe"})
        [reserved] = told(lines, "reserved")
        assert reserved["room_reserved"] == [{"place": "Garage", "port": "Bay", "room": 1}]
        assert reserved["subnet_marking_stamps"] == {"Garage": 1}, "the subnet's stamp moves too"
        outer = result(await h.send("get_state"))["marking"]["places"]["Garage"]["ports"]["Bay"]
        inner = result(await h.send("get_state", {"path": [{"place": "Garage"}]}))
        assert inner["marking_stamp"] == 1 and state["marking_stamp"] + 1 == reserved["marking_stamp"]
        assert (outer["out"], outer["coming"]) == (inner["marking"]["places"]["Bay"]["out"],
                                                  inner["marking"]["places"]["Bay"]["coming"]) == (0, 1)
        lines = await h.send("launch", {"transition": "Maybe", "wait": True})
        [landed] = told(lines, "landed")
        assert landed["produced"] == [] and landed["subnet_marking_stamps"] == {"Garage": 2}, (
            "the room freed, though nothing landed there"
        )


class TestRoomInACarriedNet:

    @pytest.mark.asyncio
    async def test_a_firing_names_the_carried_place_by_the_nets_nested_id_and_a_full_one_holds_it_back(self, monkeypatch):
        h = await loaded("trays")
        state = result(await h.send("get_state"))
        unit = state["marking"]["places"]["Field"]["tokens"][0]["nets"][0]["nested_id"]
        await h.send("inject", {"place": "Orders", "token": "a"})
        starts = HeldStarts(monkeypatch)
        lines = await h.send("fire", {"transition": "Hand Over"}, land=False)
        [launched] = told(lines, "launched")
        assert launched["room_reserved"] == [{"place": "Orders In", "nested_id": unit, "room": 1}]
        flying = result(await h.send("get_state"))["transitions"]["Hand Over"]["in_flight"]
        assert flying[0]["room_reserved"] == launched["room_reserved"]
        inner = result(await h.send("get_state", {"nested_id": unit}))["marking"]["places"]["Orders In"]
        assert (inner["count"], inner["out"], inner["coming"]) == (0, 0, 1)
        starts.open.set()
        await h.land()
        lines = await h.send("inject", {"place": "Orders", "token": "b"})
        [enabled] = told(lines, "enabled")
        assert enabled["transitions"]["Hand Over"]["held_back"] == {
            "limit": "room", "arc": "unit", "place": "Orders In", "nested_id": unit,
        }
        refused = error(await h.send("fire", {"transition": "Hand Over"}))
        assert refused["code"] == "not_enabled" and "no room in place 'Orders In'" in refused["message"]

    @pytest.mark.asyncio
    async def test_a_firing_that_lands_in_the_call_that_launched_it_still_names_the_carried_place(self):
        """``Hand Over`` passes the unit on to ``Done``, inline, so it has landed and the unit
        has left ``Field`` by the time its ``launched`` is written: the place it reserved
        room in is named by the net as it stood at the launch."""

        def unit() -> Net:
            return NetOperations.build([Place("Orders In", str, port=True, capacity=1)])

        def hand_over(order: str, unit: Net) -> PassOn[Net]:
            NestedNets.put(unit, "Orders In", [PassOn(order)])
            return PassOn(unit)

        @petri_net(name="moving")
        def moving() -> Net:
            return NetOperations.build([
                Place("Orders", str, ["a"]),
                Place("Field", Net, [unit()], nested=True),
                Place("Done", Net, nested=True),
                Transition(
                    "Hand Over", hand_over,
                    inputs=[
                        Arcs.take("order", "Orders"),
                        Arcs.take("unit", "Field", reaches=(Arcs.reach("Orders In", passes_on="order"),)),
                    ],
                    outputs=[Arcs.output("unit", "Done", passes_on="unit")], inline=True,
                ),
            ], exposed=True)

        h = Harness(moving)
        await h.loaded("moving")
        state = result(await h.send("get_state"))
        unit_id = state["marking"]["places"]["Field"]["tokens"][0]["nets"][0]["nested_id"]
        lines = await h.send("fire", {"transition": "Hand Over"})
        assert [method for method in methods(lines) if method in ("launched", "landed")] == ["launched", "landed"]
        [launched] = told(lines, "launched")
        assert launched["room_reserved"] == [{"place": "Orders In", "nested_id": unit_id, "room": 1}]


# --- the refusals --------------------------------------------------------------------------------


class TestRefusedWrites:

    @pytest.mark.asyncio
    async def test_an_inject_into_a_full_place_is_place_full_and_nothing_changes(self):
        h = await loaded("pantry")
        await h.send("fire", {"transition": "Pour"})
        await h.send("fire", {"transition": "Pour"})
        before = result(await h.send("get_state"))
        refused = await h.send("inject", {"place": "Cup", "token": 9})
        assert methods(refused) == ["error"] and error(refused)["code"] == "place_full"
        assert error(refused)["message"] == (
            "an inject at place 'Cup' is refused: place 'Cup' has a capacity of 2 and holds 2, 2 of them held by "
            "firings reserved, in flight or between tries, so it has room for 0 and not for 1"
        )
        after = result(await h.send("get_state"))
        assert after["marking_stamp"] == before["marking_stamp"] and after["marking"] == before["marking"]

    @pytest.mark.asyncio
    async def test_an_inject_at_a_port_into_a_full_place_is_place_full(self):
        h = await loaded("garage")
        await h.send("inject", {"place": "Garage", "port": "Bay", "token": 1})
        await h.send("inject", {"place": "Garage", "port": "Bay", "token": 2})
        assert error(await h.send("inject", {"place": "Garage", "port": "Bay", "token": 3}))["code"] == "place_full"
        assert error(await h.send("inject", {"path": [{"place": "Garage"}], "place": "Bay", "token": 3}))["code"] == (
            "place_full"
        )

    @pytest.mark.asyncio
    async def test_place_full_comes_after_every_other_refusal_of_an_inject(self):
        h = await loaded("closed-pantry")
        await h.send("fire", {"transition": "Pour"})
        await h.send("fire", {"transition": "Pour"})
        assert error(await h.send("inject", {"place": "Cup", "token": 9}))["code"] == "encapsulated_net"
        h = await loaded("pantry")
        await h.send("fire", {"transition": "Pour"})
        await h.send("fire", {"transition": "Pour"})
        assert error(await h.send("inject", {"place": "Cup", "token": "nine"}))["code"] == "invalid_token"
        assert error(await h.send("inject", {"place": "Nowhere", "token": 9}))["code"] == "unknown_place"
        assert error(await h.send("inject", {"place": "Cup", "token": 9}))["code"] == "place_full", "and then"

    @pytest.mark.asyncio
    async def test_a_press_that_would_leave_fewer_than_the_minimum_is_below_minimum_and_nothing_changes(self):
        h = await loaded("pantry")
        before = result(await h.send("get_state"))
        refused = await h.send("press", {"control": "clear"})
        assert methods(refused) == ["error"] and error(refused)["code"] == "below_minimum"
        assert error(refused)["message"] == (
            "a press of 'clear' is refused: place 'Stock' keeps 2, and it would be left with 0 of the 5 present"
        )
        after = result(await h.send("get_state"))
        assert after["marking"] == before["marking"] and after["marking_stamp"] == before["marking_stamp"]

    @pytest.mark.asyncio
    async def test_a_press_that_would_take_a_place_over_its_capacity_is_place_full(self):
        h = await loaded("pantry")
        refused = await h.send("press", {"control": "top_up"})
        assert methods(refused) == ["error"] and error(refused)["code"] == "place_full"
        assert result(await h.send("get_state"))["marking"]["places"]["Cup"]["count"] == 0

    @pytest.mark.asyncio
    async def test_the_kiln_s_break_one_at_the_shelf_s_minimum_is_below_minimum_and_nothing_changes(self):
        """The conformance net ``kiln`` (PROTOCOL.md §11), whose transcript masks the
        message this checks."""
        from tests.protocol_nets.kiln import kiln

        h = Harness(kiln)
        await h.loaded("kiln")
        for pot in ("g1", "g2"):
            await h.send("inject", {"place": "Greenware", "token": {"id": pot}})
        await h.send("fire", {"transition": "Load"})
        await h.send("launch", {"transition": "Load", "wait": True})
        await h.send("fire", {"transition": "Fire", "wait": True})
        before = result(await h.send("get_state"))
        assert before["marking"]["places"]["Shelf"]["count"] == 2
        refused = await h.send("press", {"control": "break_one"})
        assert methods(refused) == ["error"] and error(refused)["code"] == "below_minimum"
        assert error(refused)["message"] == (
            "a press of 'break_one' is refused: place 'Shelf' keeps 2, and it would be left with 1 of the 2 present"
        )
        after = result(await h.send("get_state"))
        assert after["marking"] == before["marking"] and after["marking_stamp"] == before["marking_stamp"]


# --- the library's reader ------------------------------------------------------------------------


class TestHeldBackAsAValue:

    def test_names_the_limit_the_arc_and_the_place(self):
        net = build_pantry()
        assert TransitionStatuses.of(net, "Stack").held_back is None, "enabled"
        asyncio.run(NetOperations.fire(net, "Stack"))
        assert TransitionStatuses.of(net, "Stack").held_back == HeldBack(limit="minimum", arc="items", place="Stock", asked=1, had=0)
        asyncio.run(NetOperations.fire(net, "Pour"))
        asyncio.run(NetOperations.fire(net, "Pour"))
        assert TransitionStatuses.of(net, "Pour").held_back == HeldBack(limit="room", arc="cup", place="Cup", asked=1, had=0)
        assert PlaceLimits.why_held_back(net, net.transition_named("Pour"), NetOperations.maps(net)) == (
            "no room in place 'Cup': it has room for 0 and the firing needs 1"
        ), "the words stay"

    def test_is_none_where_something_else_holds_it_back_and_where_no_arc_touches_a_limit(self):
        net = build_pantry()
        asyncio.run(NetOperations.fire(net, "Pour"))
        asyncio.run(NetOperations.fire(net, "Pour"))
        NetOperations.switch_off(net, "Pour")
        assert TransitionStatuses.of(net, "Pour").held_back is None, "switched off"
        NetOperations.switch_on(net, "Pour")
        assert TransitionStatuses.of(net, "Pour").held_back is not None
        assert TransitionStatuses.of(net, "Spill").held_back is None, "no binding: Cup is empty"
        net = NetOperations.build([
            Place("Jug", int, [1]), Place("Cup", int, capacity=1),
            Transition("Pour", one, inputs=[Arcs.take("x", "Jug")], outputs=[Arcs.output("c", "Cup", passes_on="x")],
                       waits_for_launch=True),
        ])
        asyncio.run(NetOperations.fire(net, "Pour"))
        assert TransitionStatuses.of(net, "Pour").held_back is None, "its auto-concurrency reached"
        assert TransitionStatuses.of(build_garage().place_named("Garage").subnet, "Leave").held_back is None
        with pytest.raises(UnknownTransitionError):
            TransitionStatuses.of(net, "Nowhere")

    def test_a_carried_net_s_place_is_named_by_the_path_of_the_oldest_token(self):
        from tests.protocol_nets.trays import trays

        net = trays()
        [unit_id] = net.place_named("Field").token_ids
        NestedNets.put(net, "Orders", ["a"])
        asyncio.run(NetOperations.fire(net, "Hand Over", wait=True))
        NestedNets.put(net, "Orders", ["b"])
        assert TransitionStatuses.of(net, "Hand Over").held_back == HeldBack(
            limit="room", arc="unit", place=CarriedPlace((PathStep("Field", unit_id, ""),), "Orders In"), asked=1, had=0,
        )


# --- a net without limits ------------------------------------------------------------------------


class TestANetWithoutLimitsPaysNothing:

    @pytest.mark.asyncio
    async def test_telling_its_state_and_enabled_works_out_no_holding_and_no_reason(self, monkeypatch):
        calls: list[str] = []
        for name in ("holding", "_holding", "_taken_from", "_why"):
            original = getattr(PlaceLimits, name)

            def counted(*args, _name=name, _original=original, **kwargs):
                calls.append(_name)
                return _original(*args, **kwargs)

            monkeypatch.setattr(PlaceLimits, name, staticmethod(counted))
        h = await loaded("plain")
        await h.send("get_state")
        await h.send("fire", {"wait": True})
        await h.send("fire", {"wait": True})
        state = result(await h.send("get_state"))
        assert state["transitions"]["Move"]["enabled"] is False
        assert calls == [], "nothing of a place's limits is worked out"
        h = await loaded("pantry")
        await h.send("get_state")
        assert "holding" in calls and "_taken_from" not in calls, "a place with a capacity only"


class TestTheOrderOfTheRoomReserved:

    @pytest.mark.asyncio
    async def test_is_the_order_of_the_output_arcs(self):
        def split(x: int) -> Results:
            return Results(b=x, a=x)

        @petri_net(name="split")
        def splitting() -> Net:
            return NetOperations.build([
                Place("In", int, [1]), Place("A", int, capacity=1), Place("B", int, capacity=1),
                Transition("Split", split, inputs=[Arcs.take("x", "In")],
                           outputs=[Arcs.output("b", "B"), Arcs.output("a", "A")], waits_for_launch=True),
            ], exposed=True)

        h = Harness(splitting)
        await h.loaded("split")
        [reserved] = told(await h.send("fire", {"transition": "Split"}), "reserved")
        assert reserved["room_reserved"] == [{"place": "B", "room": 1}, {"place": "A", "room": 1}]

    @pytest.mark.asyncio
    async def test_then_carried_nets_by_arc_then_token_oldest_first_then_entry_then_net(self):
        class Pair(BaseModel):
            front: Net
            back: Net

            def __petritype_nets__(self) -> dict[str, Net]:
                return {"front": self.front, "back": self.back}

        def a_pair() -> Pair:
            def side(template: str, seats: int) -> Net:
                return NetOperations.build([
                    Place("Seats", str, port=True, capacity=seats), Place("Notes", str, port=True, capacity=3),
                ], template=template, exposed=True)
            return Pair(front=side("Front", 4), back=side("Back", 5))

        def visit(pairs: list[Pair], spare: Pair) -> Results:
            return Results(log=None, pairs=[PassOn(pair) for pair in pairs], spare=PassOn(spare))

        @petri_net(name="pairs")
        def pairs() -> Net:
            reach = [Arcs.reach("Seats", at_most=1), Arcs.reach("Notes", at_most=2)]
            return NetOperations.build([
                Place("Pairs", Pair, [a_pair(), a_pair()], nested=True, stepping="passive"),
                Place("Spares", Pair, [a_pair()], nested=True, stepping="passive"),
                Place("Log", int, capacity=1),
                Transition(
                    "Visit", visit, inline=True, waits_for_launch=True,
                    inputs=[
                        Arcs.take("pairs", "Pairs", list_of=2, reaches=reach), Arcs.take("spare", "Spares", reaches=reach),
                    ],
                    outputs=[
                        Arcs.output("log", "Log", at_least=0, at_most=1),
                        Arcs.output("pairs", "Pairs", passes_on="pairs"),
                        Arcs.output("spare", "Spares", passes_on="spare"),
                    ],
                ),
            ], exposed=True)

        h = Harness(pairs)
        await h.loaded("pairs")
        places = result(await h.send("get_state"))["marking"]["places"]
        nets = [
            {net["name"]: net["nested_id"] for net in token["nets"]}
            for place in ("Pairs", "Spares") for token in places[place]["tokens"]
        ]
        expected = [
            {"place": "Log", "room": 1},
            *(
                {"place": entry, "nested_id": token[side], "room": room}
                for token in nets for entry, room in (("Seats", 1), ("Notes", 2)) for side in ("front", "back")
            ),
        ]
        [reserved] = told(await h.send("fire", {"transition": "Visit"}), "reserved")
        assert reserved["room_reserved"] == expected
        [entry] = result(await h.send("get_state"))["transitions"]["Visit"]["reserved"]
        assert entry["room_reserved"] == expected


# --- the twins -----------------------------------------------------------------------------------


class TestTheConformanceNetsDeclareAsTheirTwinsDo:

    @staticmethod
    def reaches(net: Net, transition: str) -> list[list[dict]]:
        return [arc["reaches"] for arc in arcs_of(net) if arc["transition"] == transition and "reaches" in arc]

    def test_a_transition_function_that_moves_its_token_into_a_carried_net_declares_passing_on(self):
        from examples.tokens_as_nets.transit import build_city
        from tests.protocol_nets.post_office import post_office
        from tests.protocol_nets.trays import trays

        city = build_city()
        assert self.reaches(city, "Board Depot") == [
            [{"place": "Door", "count": {"as_many_as": "passenger"}, "passes_on": "passenger"}],
        ]
        assert self.reaches(trays(), "Hand Over") == [
            [{"place": "Orders In", "count": {"as_many_as": "order"}, "passes_on": "order"}],
        ]
        assert self.reaches(post_office(), "Deliver") == [
            [{"place": "Inbox", "count": {"as_many_as": "letter"}, "passes_on": "letter"}],
        ]

    def test_a_transition_function_that_only_removes_from_a_carried_net_states_its_removal_and_no_put(self):
        from examples.tokens_as_nets.transit import build_city
        from tests.protocol_nets.trays import trays

        city = build_city()
        assert self.reaches(city, "Alight Central") == [[{"place": "Door", "removes": 1}]]
        assert self.reaches(city, "Arrive") == [[
            {"place": "Doors Closed", "removes_at_least": 0, "removes_at_most": "any"},
            {"place": "Doors Open"}, {"place": "Announcements"},
        ]]
        assert self.reaches(trays(), "Collect") == [
            [{"place": "Shots Out", "removes_at_least": 1, "removes_at_most": "any"}],
        ]


class TestANetThatArrivesWithNoRoomDeclared:

    @pytest.mark.asyncio
    async def test_an_inject_of_a_net_whose_port_with_a_capacity_an_arc_reaches_with_no_most_is_invalid_token(self):
        from tests.protocol_nets.trays import unit_template

        def use(unit: Net) -> PassOn[Net]:
            return PassOn(unit)

        @petri_net(name="hall")
        def hall() -> Net:
            return NetOperations.build([
                Place("Field", Net, nested=True),
                Transition("Use", use, inputs=[Arcs.take("unit", "Field", reaches=("Orders In",))],
                           outputs=[Arcs.output("unit", "Field", passes_on="unit")]),
            ], exposed=True)

        assert unit_template().place_named("Orders In").capacity == 1
        h = Harness(hall)
        await h.loaded("hall")
        unit = {"template": "Unit", "marking": {"Orders In": [], "Shots Out": []}, "params": {},
                "switched_on": {"Fire": True}, "stepping": {}}
        refused = error(await h.send("inject", {"place": "Field", "token": unit}))
        assert refused["code"] == "invalid_token" and "declares no most" in refused["message"]
        assert result(await h.send("get_state"))["marking"]["places"]["Field"]["count"] == 0
