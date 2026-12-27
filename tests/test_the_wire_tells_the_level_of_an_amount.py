"""The state of a net with quantitative places (PROTOCOL.md §5, §5.2, §5.3): what each such place
holds, what each firing under way moves and reads there, what holds a transition back, in numbers,
and what the net waits for where that is an amount. A request for tokens that names such a place is
refused, and one that names none passes it by."""

import asyncio
import json
from typing import Any, Optional

import pytest

from petritype import (
    AmountArc, Arcs, BindingFunctions, Candidates, InputArc, Net, NetOperations, Place, QuantitativePlace, SubnetPlace, Templates, Transition,
    TransitionStatuses,
)
from petritype.core.events import Port
from petritype.runner import protocol as wire
from tests.test_runner_owner import Harness, result


def nothing(**_: Any) -> None:
    return None


def move(name: str, *arcs: Any, function: Any = None, **declared: Any) -> Transition:
    return Transition(
        name, function, inputs=[arc for arc in arcs if isinstance(arc, InputArc)],
        outputs=[arc for arc in arcs if not isinstance(arc, InputArc)], **{"auto_concurrency": 9, **declared},
    )


def waiting(name: str, *arcs: Any, **declared: Any) -> Transition:
    return move(name, *arcs, waits_for_launch=True, **declared)


def factory(*nodes: Any, **declared: Any) -> Any:
    """A net's factory that builds ``nodes`` once, for one runner."""
    def net() -> Net:
        return NetOperations.build(list(nodes), **declared)
    return net


def asked(build: Any, *requests: tuple) -> list[list]:
    """The lines a runner answers each of ``requests`` with, a method and its params, the net of ``build``
    loaded; each as its line is read, the text JSON writes decoded."""
    async def ask() -> list[list]:
        harness = Harness(build)
        lines = await harness.send("load", {"net": build.__name__})
        assert "result" in lines[-1], lines
        return [await harness.send(method, dict(*params)) for method, *params in requests]

    return json.loads(json.dumps(asyncio.run(ask()), allow_nan=False))


def state(build: Any, *requests: tuple, **params: Any) -> dict:
    """The state ``get_state`` gives after ``requests``, which a reader takes back as it was sent."""
    told = result(asked(build, *requests, ("get_state", params))[-1])
    assert json.dumps(wire.State.model_validate(told).wire(), sort_keys=True) == json.dumps(told, sort_keys=True)
    return told


def written(value: Any) -> str:
    """``value`` as its text, by which 1 and 1.0 differ."""
    return json.dumps(value)


def error(lines: list) -> dict:
    assert "error" in lines[-1], lines
    return lines[-1]["error"]


# --- what a place holds ---


def test_a_marking_tells_what_a_quantitative_place_holds():
    net = factory(
        QuantitativePlace("Water", "real", 3), QuantitativePlace("Tank", "real", 1.5, capacity=4),
        QuantitativePlace("Till", "whole", -2, minimum=-5), Place("Orders", str, ["tea"]),
    )
    assert written(state(net)["marking"]["places"]) == written({
        "Water": {"amount": 3.0, "out": 0.0}, "Tank": {"amount": 1.5, "out": 0.0, "coming": 0.0},
        "Till": {"amount": -2, "out": 0},
        "Orders": {"count": 1, "tokens": [{"id": "1", "label": "'tea'"}]},
    })


def pump(**declared: Any) -> Any:
    """``Pump`` takes 1 of ``Water``, reads 0.5 there and puts 2 into ``Tank``, and waits for its launch."""
    return factory(
        QuantitativePlace("Water", "real", 3), QuantitativePlace("Tank", "real", 1.5, capacity=4),
        waiting("Pump", Arcs.take("water", "Water", amount=1), Arcs.read("gauge", "Water", amount=0.5),
                Arcs.output("tank", "Tank", amount=2), **declared),
    )


MOVED = [
    {"arc": "water", "place": "Water", "does": "take", "amount": 1.0},
    {"arc": "gauge", "place": "Water", "does": "read", "amount": 0.5},
    {"arc": "tank", "place": "Tank", "does": "put", "amount": 2.0},
]


def test_a_marking_tells_what_firings_took_keep_room_for_and_read():
    told = state(pump(), ("fire", {"transition": "Pump"}))
    assert written(told["marking"]["places"]) == written({
        "Water": {"amount": 2.0, "out": 1.0, "reading": 0.5}, "Tank": {"amount": 1.5, "out": 0.0, "coming": 2.0},
    })


def test_a_firing_reserved_lists_what_it_moves_and_reads():
    [reserved] = state(pump(), ("fire", {"transition": "Pump"}))["transitions"]["Pump"]["reserved"]
    assert written(reserved["amounts"]) == written(MOVED)
    assert reserved["tokens"] == [] and "room_reserved" not in reserved, "the room is told once, as the amount put"


def test_a_firing_in_flight_and_one_between_tries_list_them_too():
    def fails(**_: Any) -> None:
        raise RuntimeError("a leak")

    async def both() -> tuple[dict, dict]:
        harness = Harness(pump(function=fails, tries=2))
        await harness.send("load", {"net": "net", "clock": {"kind": "simulated", "start": "2026-01-01T00:00:00Z"}})
        await harness.send("fire", {"transition": "Pump"})
        await harness.send("launch", {"transition": "Pump"}, land=False)
        flying = result(await harness.send("get_state", land=False))["transitions"]["Pump"]
        await harness.land()
        return flying, result(await harness.send("get_state"))["transitions"]["Pump"]

    flying, between = asyncio.run(both())
    found = [*flying["in_flight"], *flying["between_tries"], *between["between_tries"]]
    assert between["between_tries"] and all(written(each["amounts"]) == written(MOVED) for each in found)


def test_a_firing_that_moves_no_amount_says_nothing_of_amounts():
    net = factory(Place("Orders", str, ["tea"]), waiting("Serve", Arcs.take("order", "Orders"), function=nothing))
    [reserved] = state(net, ("fire", {"transition": "Serve"}))["transitions"]["Serve"]["reserved"]
    assert "amounts" not in reserved


def test_a_batch_firing_tells_its_times_and_the_whole_of_what_it_moves():
    net = factory(
        QuantitativePlace("Syrup", "whole", 20), QuantitativePlace("Crates", "whole", 4, capacity=9),
        waiting("Bottle", Arcs.take("syrup", "Syrup", amount=3), Arcs.output("crate", "Crates", amount=2), batch=True),
    )
    told = state(net, ("fire", {"transition": "Bottle"}))
    [reserved] = told["transitions"]["Bottle"]["reserved"]
    assert (reserved["times"], [each["amount"] for each in reserved["amounts"]]) == (2, [6, 4])
    assert told["marking"]["places"] == {"Syrup": {"amount": 14, "out": 6}, "Crates": {"amount": 4, "out": 0, "coming": 4}}


# --- at a port ---


def tavern() -> Net:
    """``Pour`` takes 3 of the port ``Keg`` of the subnet ``Cellar``, and waits for its launch."""
    cellar = NetOperations.build([
        QuantitativePlace("Keg", "real", 5, capacity=9, port=True), Place("Rats", str, ["Roland"]),
    ], template="Cellar")
    return NetOperations.build([
        SubnetPlace("Cellar", cellar), waiting("Pour", Arcs.take("beer", Port("Cellar", "Keg"), amount=3)),
    ])


def test_a_port_tells_the_same_level_in_the_states_of_both_nets():
    fire, level = ("fire", {"transition": "Pour"}), {"amount": 2.0, "out": 3.0, "coming": 0.0}
    around = state(tavern, fire)
    assert around["marking"]["places"]["Cellar"]["ports"] == {"Keg": level}
    assert around["marking"]["places"]["Cellar"]["subnet"]["count"] == 1, "a number is no token"
    [reserved] = around["transitions"]["Pour"]["reserved"]
    assert reserved["amounts"] == [{"arc": "beer", "place": "Cellar", "port": "Keg", "does": "take", "amount": 3.0}]
    assert state(tavern, fire, path=[{"place": "Cellar"}])["marking"]["places"]["Keg"] == level


def test_a_net_a_token_carries_tells_its_own():
    Templates.register("a cellar with a keg", lambda: NetOperations.build([QuantitativePlace("Keg", "real", 1.5)]))
    try:
        net = factory(Place("Cellars", Net, [Templates.build("a cellar with a keg")], nested=True))
        told = state(net, path=[{"place": "Cellars", "token": "1", "net": ""}])
    finally:
        Templates.forget("a cellar with a keg")
    assert told["marking"]["places"] == {"Keg": {"amount": 1.5, "out": 0.0}}


def test_a_quantitative_place_carries_no_net_to_go_down_into():
    [lines] = asked(pump(), ("get_state", {"path": [{"place": "Water", "token": "1", "net": ""}]}))
    assert error(lines)["code"] == "unknown_net"


# --- what holds a transition back ---


def held_back(*nodes: Any, name: str = "Pump", fired: tuple = (), **declared: Any) -> Optional[dict]:
    return state(
        factory(*nodes, **declared), *(("fire", {"transition": each}) for each in fired),
    )["transitions"][name].get("held_back")


def test_a_shortage_and_a_lack_of_room_are_told_with_their_numbers():
    water = QuantitativePlace("Water", "real", 3, minimum=1)
    assert written(held_back(water, move("Pump", Arcs.take("water", "Water", amount=2.5)))) == written(
        {"limit": "minimum", "arc": "water", "place": "Water", "asked": 2.5, "had": 2.0})
    tank = QuantitativePlace("Tank", "whole", 3, capacity=4)
    assert held_back(tank, move("Pump", Arcs.output("tank", "Tank", amount=2))) == {
        "limit": "room", "arc": "tank", "place": "Tank", "asked": 2, "had": 1}


def test_a_lack_is_told_in_figures_as_they_are_and_one_that_rounding_makes_is_none():
    water = QuantitativePlace("Water", "real", 0.1 + 0.7)
    told = held_back(water, move("Pump", Arcs.take("water", "Water", amount=0.801)))
    assert told == {"limit": "minimum", "arc": "water", "place": "Water", "asked": 0.801, "had": 0.7999999999999999}
    water = QuantitativePlace("Water", "real", 0.1 + 0.7)
    net = NetOperations.build([water, move("Pump", Arcs.take("water", "Water", amount=0.8))])
    assert TransitionStatuses.of(net, "Pump").enabling.enabled


def test_what_is_read_there_is_told_beside_the_minimum():
    told = held_back(
        QuantitativePlace("Water", "real", 5, minimum=1), waiting("Look", Arcs.read("gauge", "Water", amount=3), function=nothing),
        move("Pump", Arcs.take("water", "Water", amount=4.5), Arcs.read("own", "Water", amount=2)), fired=("Look",),
    )
    assert told == {
        "limit": "minimum", "arc": "water", "place": "Water", "asked": 4.5, "had": 4.0, "also": [
            {"limit": "own_read", "arc": "water", "place": "Water", "asked": 4.5, "had": 3.0},
            {"limit": "read", "arc": "water", "place": "Water", "asked": 4.5, "had": 2.0},
        ]}


def gives(amount: float) -> Any:
    def give(water: AmountArc[float]) -> dict[str, float]:
        return {"extent": amount}
    return BindingFunctions.function(give)


@pytest.mark.parametrize("arcs, told", [
    ([Arcs.take("water", "Water", amount="extent", at_most=2)], {"arc": "water", "place": "Water"}),
    ([Arcs.take("water", "Water", amount="extent"), Arcs.output("tank", "Tank", amount="extent", at_most=2)],
     {"arc": "tank", "place": "Tank"}),
])
def test_an_amount_above_an_arc_s_own_most_names_that_arc(arcs, told):
    found = held_back(
        QuantitativePlace("Water", "real", 5), QuantitativePlace("Tank", "real"), move("Pump", *arcs, binding_function=gives(3.0)),
    )
    assert found == {"limit": "at_most", **told, "asked": 3.0, "had": 2.0}


def test_a_given_amount_that_others_reads_leave_too_little_for_is_held_back_by_the_read():
    found = held_back(
        QuantitativePlace("Water", "real", 5), waiting("Look", Arcs.read("gauge", "Water", amount=3), function=nothing),
        move("Pump", Arcs.take("water", "Water", amount="extent"), binding_function=gives(3.0)), fired=("Look",),
    )
    assert found == {"limit": "read", "arc": "water", "place": "Water", "asked": 3.0, "had": 2.0}


def test_a_place_at_a_port_is_named_by_both_names():
    cellar = NetOperations.build([QuantitativePlace("Keg", "whole", 1, port=True)], template="Cellar")
    found = held_back(SubnetPlace("Cellar", cellar), move("Pump", Arcs.take("beer", Port("Cellar", "Keg"), amount=2)))
    assert found == {"limit": "minimum", "arc": "beer", "place": "Cellar", "port": "Keg", "asked": 2, "had": 1}


def test_enabled_tells_anew_when_only_the_figure_changes():
    net = factory(
        QuantitativePlace("Water", "whole", 5), move("Pump", Arcs.take("water", "Water", amount=9)),
        waiting("Sip", Arcs.take("water", "Water", amount=1)),
    )
    [lines] = asked(net, ("fire", {"transition": "Sip"}))
    [enabled] = [line["params"] for line in lines if line.get("method") == "enabled"]
    assert enabled["transitions"]["Pump"]["held_back"] == {
        "limit": "minimum", "arc": "water", "place": "Water", "asked": 9, "had": 4}


def test_an_arc_of_tokens_above_its_most_tells_no_number_as_ever():
    def every(orders: Candidates[str]) -> dict[str, list[str]]:
        return {"orders": list(orders)}

    def pack(orders: list[str]) -> None:
        return None

    told = held_back(
        Place("Orders", str, ["tea", "ale"]), move(
            "Pump", Arcs.take("orders", "Orders", list_of="all", at_most=1), function=pack,
            binding_function=BindingFunctions.function(every),
        ),
    )
    assert told == {"limit": "at_most", "arc": "orders", "place": "Orders"}


# --- what a net waits for ---


def test_a_net_that_waits_for_a_read_to_end_names_the_amount_and_the_firing():
    def net() -> Net:
        return NetOperations.build([
            QuantitativePlace("Water", "real", 5),
            move("Look", Arcs.read("gauge", "Water", amount=3), Arcs.take("go", "Go"), function=lambda go: None, inline=False),
            move("Pump", Arcs.take("water", "Water", amount=3)), Place("Go", str, ["now"]),
        ])

    async def read() -> dict:
        harness = Harness(net)
        await harness.send("load", {"net": "net"})
        await harness.send("fire", {"transition": "Look"}, land=False)
        told = result(await harness.send("get_state", land=False))
        await harness.land()
        return told

    told = json.loads(json.dumps(asyncio.run(read())))
    assert told["transitions"]["Pump"]["waiting_for_free_token"] is True
    found = told["waiting"]
    assert "transition 'Pump' waits for" in found.pop("words")
    assert written(found) == written({
        "kind": "free_token", "transition": "Pump", "amount": {"place": "Water", "amount": 3.0}, "use": "take",
        "holder": {"firing": 1, "transition": "Look", "state": "reads"},
    })
    assert wire.Waiting.model_validate(told["waiting"] | {"words": ""}).wire() == {**found, "words": ""}


# --- a request for tokens ---


@pytest.mark.parametrize("method, params", [
    ("get_place_tokens", {"place": "Water"}), ("query", {"places": ["Water"]}), ("distinct", {"key": "k", "places": ["Water"]}),
    ("set_filter", {"places": ["Tank", "Orders"]}),
])
def test_a_request_for_the_tokens_of_a_quantitative_place_is_refused(method, params):
    net = factory(
        QuantitativePlace("Water", "real"), QuantitativePlace("Tank", "real"), Place("Orders", str, ["tea"]), exposed=True,
    )
    named = "Tank" if method == "set_filter" else "Water"
    told = error(asked(net, (method, params))[0])
    assert told == {
        "code": "quantitative_place",
        "message": f"asking for the tokens of place {named!r} is refused: place {named!r} is a quantitative place, which holds "
                   f"a number and no tokens",
    }


def test_a_port_that_holds_an_amount_is_refused_likewise():
    port = {"place": "Cellar", "port": "Keg"}
    for request in (("get_place_tokens", port), ("query", {"places": [port]}), ("distinct", {"key": "k", "places": [port]})):
        assert error(asked(tavern, request)[0])["code"] == "quantitative_place"


def test_a_query_that_names_no_place_passes_an_amount_by_and_a_filter_hides_none():
    net = factory(QuantitativePlace("Water", "real", 2.0), Place("Orders", str, ["tea"]), Place("Weather", str, ["wet"]))
    everything, prefixed, filtering, read = asked(
        net, ("query", {}), ("query", {"prefix": "W"}), ("set_filter", {"prefix": "W"}), ("get_state", {}),
    )
    assert [match["place"] for match in result(everything)["matches"]] == ["Orders", "Weather"]
    assert [match["place"] for match in result(prefixed)["matches"]] == ["Weather"]
    assert result(filtering)["marking_stamp"] == 0
    places = result(read)["marking"]["places"]
    assert places["Water"] == {"amount": 2.0, "out": 0.0} and (places["Orders"]["matching"], places["Weather"]["matching"]) == (0, 1)
