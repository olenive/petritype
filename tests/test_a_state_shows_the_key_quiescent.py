"""Where a net's state shows the key ``quiescent`` (``rules/nets-inside-nets.md`` 24): at a place
where an arc of the place's own net has a filter that names it, and nowhere else. A query and
``distinct`` over the wire read it at any place that holds nets; a connection's filter does not."""

import json
from typing import Any, Callable

import pytest

from petritype import Arcs, Filters, Key, KeyFailedError, Net, NetOperations, Place, Port, Query, SubnetPlace, Transition, petri_net
from petritype.core.keys import Keys
from petritype.runner.protocol import ErrorCode
from petritype.runner.translate import Tokens
from scrapped_cars import QUIESCENT, Counted, Yard, external
from tests.test_runner_owner import Harness, result

FILTER = json.loads('{"function": "equal", "key": "quiescent", "value": true}')
VALVE = Counted()


def crush(car: Net) -> int:
    return 1


@petri_net(name="two lots")
def two_lots() -> Net:
    """``Cars``, where ``Crush`` filters on the key, and ``Shed``, where nothing does. A fire that leaves
    the choice to the net drains the first car."""
    return Yard.yard(Yard.car(1), Yard.car(0), crush=crush, more=(
        Place("Shed", Net, [Yard.car(0)], nested=True, keys={"plate": Key(lambda car: 7, kind=int)}), Place("Labels", int, [7]),
    ), keys={"plate": Key(lambda car: 7, kind=int)}, stepping="inner_first", params={"finished": True})


def test_a_state_shows_the_key_only_where_an_arc_filters_on_it():
    yard = two_lots()
    cars, shed = yard.place("Cars"), yard.place("Shed")
    assert [Keys.of(cars, token) for token in cars.tokens] == [{"plate": 7, "quiescent": False}, {"plate": 7, "quiescent": True}]
    assert [match.keys for match in Query.matches(yard)] == [
        {"plate": 7, "quiescent": False}, {"plate": 7, "quiescent": True}, {"plate": 7}, {},
    ]
    assert Keys.of(shed, shed.tokens[0]) == {"plate": 7}


@pytest.mark.asyncio
async def test_the_wire_shows_the_key_in_the_topology_and_in_the_token_entries():
    harness = Harness(two_lots)
    await harness.loaded("two lots")
    state = result(await harness.send("get_state"))
    keys = {place["name"]: place.get("keys") for place in state["topology"]["places"]}
    plate = {"name": "plate", "kind": "whole"}
    assert keys == {"Cars": [plate, {"name": "quiescent", "kind": "boolean"}], "Scrap": None, "Shed": [plate], "Labels": None}
    places = state["marking"]["places"]
    assert [token["keys"] for token in places["Cars"]["tokens"]] == [
        {"plate": 7, "quiescent": False}, {"plate": 7, "quiescent": True},
    ]
    assert [token["keys"] for token in places["Shed"]["tokens"]] == [{"plate": 7}] and "keys" not in places["Labels"]["tokens"][0]
    page = result(await harness.send("get_place_tokens", {"place": "Cars"}))
    assert [token["keys"]["quiescent"] for token in page["tokens"]] == [False, True]

    lines = await harness.send("fire")
    assert not [line for line in lines if line.get("method") in ("mutated", "added", "removed")], "no event tells the key"
    page = result(await harness.send("get_place_tokens", {"place": "Cars"}))
    assert [token["keys"]["quiescent"] for token in page["tokens"]] == [True, True]


@pytest.mark.asyncio
async def test_the_wire_reads_the_key_in_a_query_at_any_place_that_holds_nets():
    harness = Harness(two_lots)
    await harness.loaded("two lots")
    found = result(await harness.send("query", {"filter": FILTER}))
    assert [(match["place"], match["token"]["id"]) for match in found["matches"]] == [("Cars", "2"), ("Shed", "3")]
    assert "quiescent" not in found["matches"][1]["token"]["keys"]
    assert result(await harness.send("distinct", {"key": "quiescent"}))["values"] == [False, True]
    assert result(await harness.send("distinct", {"key": "quiescent", "places": ["Labels"]}))["values"] == []
    less = {"function": "less_than", "key": "quiescent", "value": 1}
    [refused] = await harness.send("query", {"filter": less})
    assert refused["error"]["code"] == ErrorCode.INVALID_PARAMS.value


@pytest.mark.asyncio
async def test_a_connection_s_filter_reads_the_key_and_no_line_tells_that_it_has_turned():
    harness = Harness(two_lots)
    await harness.loaded("two lots")
    result(await harness.send("set_filter", {"filter": FILTER}))

    async def shown() -> tuple[int, int, list[str]]:
        page = result(await harness.send("get_place_tokens", {"place": "Cars"}))
        return page["count"], page["matching"], [token["id"] for token in page["tokens"]]

    state = result(await harness.send("get_state"))
    assert await shown() == (2, 1, ["2"]) and state["marking"]["places"]["Cars"]["matching"] == 1
    lines = await harness.send("fire")
    assert not [line for line in lines if line.get("method") in ("added", "removed", "mutated", "hidden")]
    assert await shown() == (2, 2, ["1", "2"])

    lines = await harness.send("inject", {"path": [{"place": "Cars", "token": "2", "net": ""}], "place": "Oil", "token": 1})
    result(lines)
    assert not [line for line in lines if line.get("method") in ("added", "removed", "mutated", "hidden")]
    assert await shown() == (2, 1, ["1"])

    held = json.loads('{"function": "equal", "key": "quiescent", "parameter": "finished"}')
    result(await harness.send("set_filter", {"filter": held}))
    lines = await harness.send("set_param", {"param": "finished", "value": False})
    assert [line["params"]["id"] for line in lines if line.get("method") == "removed"] == ["1", "3"], "a parameter is told of"
    assert [line["params"]["id"] for line in lines if line.get("method") == "added"] == ["2"]


@petri_net(name="plated yard")
def plated_yard() -> Net:
    return Yard.yard(Yard.car(1, **external(VALVE)), crush=crush, stepping="outer_first", params={"wanted": 7},
                     filter=Filters.equal("plate", 9), keys={"plate": Key(lambda car: 7, kind=int)})


@pytest.mark.asyncio
async def test_a_parameter_is_told_of_though_the_key_has_turned_meanwhile():
    VALVE.says = False
    harness = Harness(plated_yard)
    await harness.loaded("plated yard")
    plate = {"function": "equal", "key": "plate", "parameter": "wanted"}
    result(await harness.send("set_filter", {"filter": {"function": "all_of", "filters": [FILTER, plate]}}))
    VALVE.says = True
    lines = await harness.send("set_param", {"param": "wanted", "value": 8})
    assert [line["params"]["id"] for line in lines if line.get("method") == "removed"] == ["1"]


@pytest.mark.asyncio
async def test_the_tokens_that_a_firing_took_show_the_key():
    """A firing of the yard that is reserved has the car, whose oil is still there."""
    harness = Harness(held_yard)
    await harness.loaded("held yard")
    result(await harness.send("fire", {"transition": "Crush"}))
    state = result(await harness.send("get_state"))
    [reserved] = state["transitions"]["Crush"]["reserved"]
    assert [token["keys"] for token in reserved["tokens"]] == [{"quiescent": False}]


@petri_net(name="held yard")
def held_yard() -> Net:
    return Yard.yard(Yard.car(1), crush=crush, filter=Filters.present("quiescent"), waits_for_launch=True)


@petri_net(name="a lot with a port")
def lot_with_a_port() -> Net:
    lot = NetOperations.build([Place("Cars", Net, [Yard.car(0)], nested=True, port=True)], exposed=True)
    return NetOperations.build([
        SubnetPlace("Lot", lot), Place("Scrap", int),
        Transition("Crush", crush, inline=True, inputs=[Arcs.take("car", Port("Lot", "Cars"), filter=QUIESCENT)],
                   outputs=[Arcs.output("scrap", "Scrap")]),
    ], exposed=True)


@pytest.mark.asyncio
async def test_a_port_shows_the_key_in_the_state_of_the_net_whose_own_arc_filters_on_it():
    net = lot_with_a_port()
    assert [match.keys for match in Query.matches(net)] == [{"quiescent": True}]
    assert [match.keys for match in Query.matches(net.subnet("Lot"))] == [{}]

    harness = Harness(lot_with_a_port)
    await harness.loaded("a lot with a port")
    state = result(await harness.send("get_state"))
    [lot] = [place for place in state["topology"]["places"] if place["name"] == "Lot"]
    assert lot["ports"][0]["keys"] == [{"name": "quiescent", "kind": "boolean"}]
    [token] = state["marking"]["places"]["Lot"]["ports"]["Cars"]["tokens"]
    assert token["keys"] == {"quiescent": True}
    inside = result(await harness.send("get_state", {"path": [{"place": "Lot"}]}))
    assert "keys" not in inside["topology"]["places"][0] and "keys" not in inside["marking"]["places"]["Cars"]["tokens"][0]


@petri_net(name="valve yard")
def valve_yard() -> Net:
    return Yard.yard(Yard.car(1, **external(VALVE)), crush=crush, stepping="outer_first")


def of_tokens(tokens: list[dict]) -> bool:
    [token] = tokens
    return token["keys"]["quiescent"]


@pytest.mark.counts_calls
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "params", "key"), [
    ("get_state", {}, lambda told: of_tokens(told["marking"]["places"]["Cars"]["tokens"])),
    ("get_place_tokens", {"place": "Cars"}, lambda told: of_tokens(told["tokens"])),
    ("query", {}, lambda told: of_tokens([match["token"] for match in told["matches"]])),
    ("query", {"filter": FILTER}, lambda told: len(told["matches"]) == 1),
    ("distinct", {"key": "quiescent"}, lambda told: told["values"] == [True]),
], ids=["a state", "a page", "a query", "a query by the key", "distinct"])
async def test_each_read_over_the_wire_asks_a_function_that_reads_external_state_once(
    method: str, params: dict[str, Any], key: Callable[[Any], bool],
):
    VALVE.says = True
    harness = Harness(valve_yard)
    await harness.loaded("valve yard")
    for says in (False, True, False):
        VALVE.says = says
        VALVE.asked()
        assert key(result(await harness.send(method, params))) is not says
        assert VALVE.asked() == 1


@pytest.mark.asyncio
async def test_a_token_whose_own_keys_failed_still_has_the_key():
    def plate(car: Net) -> int:
        if car.place("Drained").tokens:
            raise ValueError("the plate fell off")
        return 7

    yard = Yard.yard(Yard.car(1), keys={"plate": Key(plate, kind=int)}, filter=Filters.not_equal("quiescent", True), stepping="passive")
    cars = yard.place("Cars")
    [car] = cars.tokens
    assert Tokens.keys(yard, cars, car, Keys.kept_at(cars, 0, car)) == {"plate": 7, "quiescent": True}
    with pytest.raises(KeyFailedError):
        await NetOperations.fire(car, "Drain oil")
    assert Tokens.keys(yard, cars, car, Keys.kept_at(cars, 0, car)) == {"quiescent": True}
    assert Tokens.keys(yard, cars, car) == {"quiescent": True}, "its keys worked out as they are read"
