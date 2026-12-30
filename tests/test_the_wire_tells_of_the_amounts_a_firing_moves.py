"""The lines and the log of a net with quantitative places (PROTOCOL.md §6.3, §7.1, §8, §12.7): what
a firing moves and reads there, each amount with what its place holds once the line's change is done,
so that a reader adds and subtracts nothing; and an amount added or removed from outside a firing."""

import asyncio
import json
from typing import Any

from petritype import (
    AddAmount, AmountArc, Arcs, BindingFunctions, ControlSpec, InputArc, Net, NetOperations, Place, QuantitativePlace, RemoveAmount,
    Results, SetAmount, SubnetPlace, Transition, petri_net,
)
from petritype.core.events import Port
from petritype.runner import protocol as wire
from tests.test_runner_owner import Harness, result
from tests.test_the_samples_in_the_protocol_document_are_read import read_notification
from firing_helpers import after_its_turn


def move(name: str, *arcs: Any, function: Any = None, **declared: Any) -> Transition:
    return Transition(
        name, function, inputs=[arc for arc in arcs if isinstance(arc, InputArc)],
        outputs=[arc for arc in arcs if not isinstance(arc, InputArc)], **{"auto_concurrency": 9, **declared},
    )


def waiting(name: str, *arcs: Any, **declared: Any) -> Transition:
    return move(name, *arcs, waits_for_launch=True, **declared)


def factory(*nodes: Any, **declared: Any) -> Any:
    def net() -> Net:
        return NetOperations.build(list(nodes), **declared)
    return net


def served(build: Any, *requests: tuple) -> list[list]:
    """The lines a runner answers each of ``requests`` with, the net of ``build`` loaded; each decoded
    from its text, and each notification among them read and written back as it was sent."""
    async def ask() -> list[list]:
        harness = Harness(build)
        lines = await harness.send("load", {"net": build.__name__})
        assert "result" in lines[-1], lines
        return [await harness.send(method, dict(*params)) for method, *params in requests]

    answers = json.loads(json.dumps(asyncio.run(ask()), allow_nan=False))
    for line in (line for lines in answers for line in lines if "method" in line):
        read_notification(line)
    return answers


def told(lines: list, method: str) -> list[dict]:
    return [line["params"] for line in lines if line.get("method") == method]


def written(value: Any) -> str:
    """``value`` as its text, by which 1 and 1.0 differ."""
    return json.dumps(value)


def pump(*more: Any, **declared: Any) -> Any:
    """``Pump`` takes 1 of ``Water``, reads 0.5 there and puts 2 into ``Tank``."""
    return factory(
        QuantitativePlace("Water", "real", 3), QuantitativePlace("Tank", "real", 1.5, capacity=4), *more,
        move("Pump", Arcs.take("water", "Water", amount=1), Arcs.read("gauge", "Water", amount=0.5),
             Arcs.output("tank", "Tank", amount=2), **declared),
    )


UNDER_WAY = [
    {"arc": "water", "place": "Water", "does": "take", "amount": 1.0, "level": {"amount": 2.0, "out": 1.0, "reading": 0.5}},
    {"arc": "gauge", "place": "Water", "does": "read", "amount": 0.5, "level": {"amount": 2.0, "out": 1.0, "reading": 0.5}},
    {"arc": "tank", "place": "Tank", "does": "put", "amount": 2.0, "level": {"amount": 1.5, "out": 0.0, "coming": 2.0}},
]
LANDED = [
    {**UNDER_WAY[0], "level": {"amount": 2.0, "out": 0.0}}, {**UNDER_WAY[1], "level": {"amount": 2.0, "out": 0.0}},
    {**UNDER_WAY[2], "level": {"amount": 3.5, "out": 0.0, "coming": 0.0}},
]
FAILED = [
    {**UNDER_WAY[0], "level": {"amount": 3.0, "out": 0.0}}, {**UNDER_WAY[1], "level": {"amount": 3.0, "out": 0.0}},
    {**UNDER_WAY[2], "level": {"amount": 1.5, "out": 0.0, "coming": 0.0}},
]


# --- a firing ---


def test_a_firing_tells_each_amount_with_the_level_as_it_launches_and_as_it_lands():
    [lines] = served(pump(), ("fire", {"transition": "Pump"}))
    [launched], [landed] = told(lines, "launched"), told(lines, "landed")
    assert written(launched["amounts"]) == written(UNDER_WAY) and launched["tokens"] == []
    assert written(landed["amounts"]) == written(LANDED) and landed["produced"] == []


def test_a_firing_reserved_tells_its_amounts_once_and_one_cancelled_gives_them_back():
    fire = ("fire", {"transition": "Pump"})
    reserving, launching = served(pump(waits_for_launch=True), fire, ("launch", {"transition": "Pump"}))
    [reserved], [launched], [landed] = told(reserving, "reserved"), told(launching, "launched"), told(launching, "landed")
    assert reserved["amounts"] == UNDER_WAY and landed["amounts"] == LANDED
    assert "amounts" not in launched and "tokens" not in launched
    _fire, cancelling = served(pump(waits_for_launch=True), fire, ("cancel", {"transition": "Pump"}))
    [failed] = told(cancelling, "failed")
    assert (failed["kind"], failed["amounts"]) == ("cancelled", FAILED)


def test_a_firing_that_fails_tells_what_came_back():
    def leak(**_: Any) -> None:
        raise RuntimeError("a leak")

    [lines] = served(pump(function=leak), ("fire", {"transition": "Pump"}))
    [failed] = told(lines, "failed")
    assert written(failed["amounts"]) == written(FAILED) and failed["put_back"] == []


def dissolving(most: Any, **limits: Any) -> Any:
    def dissolve() -> Results:
        return Results(gas=0.5)

    return factory(
        QuantitativePlace("Water", "real", **limits),
        move("Dissolve", Arcs.output("gas", "Water", at_most=most), function=dissolve, inline=True),
    )


def test_an_amount_left_to_the_function_is_its_most_until_it_lands():
    [lines] = served(dissolving(2, capacity=3), ("fire", {"transition": "Dissolve"}))
    [launched], [landed] = told(lines, "launched"), told(lines, "landed")
    gas = {"arc": "gas", "place": "Water", "does": "put"}
    assert launched["amounts"] == [{**gas, "amount": 2.0, "level": {"amount": 0.0, "out": 0.0, "coming": 2.0}}]
    assert landed["amounts"] == [{**gas, "amount": 0.5, "level": {"amount": 0.5, "out": 0.0, "coming": 0.0}}]


def test_one_of_any_amount_is_told_as_it_lands_alone():
    [lines] = served(dissolving("any"), ("fire", {"transition": "Dissolve"}))
    assert "amounts" not in told(lines, "launched")[0]
    assert told(lines, "landed")[0]["amounts"][0]["amount"] == 0.5


def test_the_answer_to_a_fire_tells_the_amounts_of_a_firing_that_landed():
    [lines] = served(pump(), ("fire", {"transition": "Pump"}))
    [firing] = result(lines)["firings"]
    assert (firing["status"], firing["amounts"]) == ("landed", LANDED)


def test_a_log_entry_lists_the_amounts_and_no_level():
    plain = [{key: value for key, value in each.items() if key != "level"} for each in UNDER_WAY]
    for function, outcome in ((None, "landed"), (lambda **_: None, "landed"), (lambda **_: 1 / 0, "failed")):
        [entry] = result(served(pump(function=function), ("fire", {"transition": "Pump"}), ("get_log", {}))[-1])["entries"]
        assert (entry["outcome"], written(entry["amounts"])) == (outcome, written(plain))
        assert wire.LogEntry.model_validate(entry).wire() == entry


def test_a_firing_with_no_transition_function_took_no_time():
    """In its ``landed`` and in the log, one launched at once, one reserved first and one cancelled."""
    fire, log = ("fire", {"transition": "Pump"}), ("get_log", {})
    firing, read = served(pump(), fire, log)
    [landed], [entry] = told(firing, "landed"), result(read)["entries"]
    assert (written(landed["duration_ms"]), written(entry["duration_ms"])) == ("0.0", "0.0")
    for ending, outcome in (("launch", "landed"), ("cancel", "failed")):
        *_lines, read = served(pump(waits_for_launch=True), fire, (ending, {"transition": "Pump"}), log)
        [entry] = result(read)["entries"]
        assert (entry["outcome"], written(entry["duration_ms"])) == (outcome, "0.0")


def test_a_firing_with_a_transition_function_tells_the_time_it_took():
    for inline in (True, False):
        firing, read = served(pump(function=lambda **_: None, inline=inline), ("fire", {"transition": "Pump", "wait": True}), ("get_log", {}))
        [landed], [entry] = told(firing, "landed"), result(read)["entries"]
        assert landed["duration_ms"] == entry["duration_ms"] > 0


def quay() -> Net:
    """A barge whose net empties its bilge and reserves a flush of its tank, which the crane cancels as it lifts the barge."""
    barge = NetOperations.build([
        QuantitativePlace("Bilge", "real", 1.0), QuantitativePlace("Tank", "real", 1.0), move("Empty", Arcs.take("water", "Bilge", amount=1)),
        waiting("Flush", Arcs.take("rest", "Tank", amount=0.5)),
    ], template="Barge", exposed=True)
    return NetOperations.build([
        Place("Quay", Net, [barge], nested=True),
        move("Lift", Arcs.take("barge", "Quay", cancels_reserved=True), function=lambda barge: None, inline=True, waits_for_launch=True),
    ])


def test_a_firing_with_no_transition_function_in_a_net_inside_took_no_time():
    _off, firing, _on, _lift, launching, read = served(
        quay, ("switch_off", {"transition": "Lift"}), ("start", {}), ("switch_on", {"transition": "Lift"}),
        ("fire", {"transition": "Lift"}), ("launch", {"transition": "Lift"}), ("get_log", {}),
    )
    inner = [line["event"] for lines in (firing, launching) for line in told(lines, "nested")]
    landed = [each["params"] for each in inner if each["method"] == "landed"]
    assert landed and {written(each["duration_ms"]) for each in landed} == {"0.0"}
    entries = [(each["transition"], each["outcome"], written(each["duration_ms"])) for each in result(read)["entries"] if "path" in each]
    assert ("Empty", "landed", "0.0") in entries and ("Flush", "failed", "0.0") in entries


def test_a_net_of_tokens_says_nothing_of_amounts():
    net = factory(Place("Orders", str, ["tea"]), move("Serve", Arcs.take("order", "Orders"), function=lambda order: None))
    lines, read = served(net, ("fire", {"transition": "Serve", "wait": True}), ("get_log", {}))
    assert "amount" not in written([lines, read])


# --- from outside ---


@petri_net(name="tank", controls={
    "fill": ControlSpec(label="Fill", node="", kind="button", to_command=lambda _: AddAmount("Tank", 0.5)),
    "drain": ControlSpec(label="Drain", node="", kind="button", to_command=lambda _: RemoveAmount("Tank", 1)),
    "set": ControlSpec(label="Set", node="", kind="button", to_command=lambda _: SetAmount("Tank", 0)),
})
def tank() -> Net:
    return NetOperations.build([
        QuantitativePlace("Tank", "real", 1.5, capacity=4), Place("Orders", str),
        waiting("Sip", Arcs.take("tank", "Tank", amount=0.25)),
    ], exposed=True)


def test_an_amount_added_or_removed_is_told_with_the_level_after_it():
    adding, removing = served(tank, ("press", {"control": "fill"}), ("press", {"control": "drain"}))
    [added], [removed] = told(adding, "amount_added"), told(removing, "amount_removed")
    assert written(added) == written({
        "place": "Tank", "amount": 0.5, "level": {"amount": 2.0, "out": 0.0, "coming": 0.0},
        "marking_stamp": 1, "running": False, "running_stamp": 0,
    })
    assert (removed["amount"], removed["level"]["amount"], removed["marking_stamp"]) == (1.0, 1.0, 2)


def test_a_set_is_told_as_what_was_present_removed_and_the_number_added():
    _fire, setting = served(tank, ("fire", {"transition": "Sip"}), ("press", {"control": "set"}))
    level = {"amount": 0.0, "out": 0.25, "coming": 0.0}
    writes = [line for line in setting if line.get("method", "").startswith("amount")]
    assert [(line["method"], line["params"]["amount"], line["params"]["level"]) for line in writes] == [
        ("amount_removed", 1.25, level), ("amount_added", 0.0, level),
    ]


def test_a_filter_of_the_connection_hides_no_amount():
    _set, adding = served(tank, ("set_filter", {"places": ["Orders"]}), ("press", {"control": "fill"}))
    assert told(adding, "amount_added") and not told(adding, "hidden")


# --- at a port ---


def tavern() -> Net:
    """The net around pours from the port ``Keg`` of its subnet and looks at it; the subnet brews into it."""
    cellar = NetOperations.build([
        QuantitativePlace("Keg", "whole", 5, capacity=9, port=True), Place("Malt", str, ["barley"]),
        move("Brew", Arcs.take("malt", "Malt"), Arcs.output("beer", "Keg", amount=2), function=lambda malt: None, inline=True),
    ], template="Cellar")
    return after_its_turn(NetOperations.build([
        SubnetPlace("Cellar", cellar), waiting("Pour", Arcs.take("beer", Port("Cellar", "Keg"), amount=3)),
        waiting("Look", Arcs.read("beer", Port("Cellar", "Keg"), amount=1), function=lambda beer: None),
    ]))


def test_a_change_at_a_port_moves_the_stamps_of_both_nets():
    pouring, launching, looking = served(
        tavern, ("fire", {"transition": "Pour"}), ("launch", {"transition": "Pour"}), ("fire", {"transition": "Look"}),
    )
    [reserved], [landed], [read] = told(pouring, "reserved"), told(launching, "landed"), told(looking, "reserved")
    assert reserved["amounts"] == [{
        "arc": "beer", "place": "Cellar", "port": "Keg", "does": "take", "amount": 3,
        "level": {"amount": 2, "out": 3, "coming": 0},
    }]
    stamps = [each["subnet_marking_stamps"]["Cellar"] for each in (reserved, landed, read)]
    assert stamps == sorted(set(stamps)), "each raises the subnet's stamp, a read too: what is read there is in its marking"


def test_a_firing_of_the_subnet_at_its_port_moves_the_net_around():
    lines, read = served(tavern, ("start", {}), ("get_state", {}))
    inner = [line["event"] for line in told(lines, "nested") if line["event"]["method"] in ("launched", "landed")]
    assert [each["method"] for each in inner] == ["launched", "landed"]
    assert all("outer_marking_stamp" in each["params"] for each in inner)
    assert inner[-1]["params"]["amounts"][0]["level"] == {"amount": 7, "out": 0, "coming": 0}


# --- a reader that takes every number as it is told ---


def followed(build: Any, *requests: tuple) -> None:
    """After each request, what a reader has that replaced each level by the one last told is what a
    state tells."""
    answers = served(build, *(step for request in (("get_state", {}), *requests) for step in (request, ("get_state", {}))))
    kept = result(answers[0])["marking"]["places"]
    assert any("out" in each for each in kept.values())
    for lines, read in zip(answers[2::2], answers[3::2]):
        for line in lines:
            params = line.get("params", {})
            for each in ([params] if "level" in params else params.get("amounts", [])):
                kept[each["place"]] = each["level"]
        now = result(read)["marking"]["places"]
        assert {name: kept[name] for name in now if "out" in now[name]} == {
            name: entry for name, entry in now.items() if "out" in entry
        }


def test_a_reader_adds_and_subtracts_nothing():
    fire, launch = ("fire", {"transition": "Pump"}), ("launch", {"transition": "Pump"})
    followed(pump(waits_for_launch=True), fire, launch, fire, ("cancel", {"transition": "Pump"}))
    followed(tank, ("press", {"control": "fill"}), ("fire", {"transition": "Sip"}), ("press", {"control": "set"}),
             ("cancel", {"transition": "Sip"}), ("press", {"control": "fill"}))


# --- the teaching example ---


def reaction() -> Net:
    """Up to 1.0 of acid reacts at each firing: its gas dissolves in proportion to the room left in the
    water, and the rest escapes."""
    def share_by_room(acid: AmountArc[float], water: AmountArc[float]) -> dict[str, float] | None:
        assert acid.at_most is not None and water.level.room is not None and water.level.capacity is not None
        extent = min(acid.level.available, acid.at_most)
        if extent <= 0:
            return None
        into_water = min(extent * water.level.room / water.level.capacity, water.level.room)
        return {"extent": extent, "into_water": into_water, "into_air": extent - into_water}

    return NetOperations.build([
        QuantitativePlace("Acid", "real", 3.0), QuantitativePlace("Dissolved", "real", capacity=2.0),
        QuantitativePlace("Escaped", "real"),
        move("React", Arcs.take("acid", "Acid", amount="extent", at_most=1.0), Arcs.output("water", "Dissolved", amount="into_water"),
             Arcs.output("air", "Escaped", amount="into_air"), binding_function=BindingFunctions.function(share_by_room)),
    ])


def test_the_reaction_runs_over_the_wire_to_its_stated_end():
    lines, read, log = served(reaction, ("start", {}), ("get_state", {}), ("get_log", {}))
    assert [[each["amount"] for each in landed["amounts"]] for landed in told(lines, "landed")] == [
        [1.0, 1.0, 0.0], [1.0, 0.5, 0.5], [1.0, 0.25, 0.75],
    ]
    assert told(lines, "execution_stopped")[-1]["reason"] == "no_enabled_transitions"
    assert result(read)["marking"]["places"] == {
        "Acid": {"amount": 0.0, "out": 0.0}, "Dissolved": {"amount": 1.75, "out": 0.0, "coming": 0.0},
        "Escaped": {"amount": 1.25, "out": 0.0},
    }
    assert len(result(log)["entries"]) == 3
    followed(reaction, *[("fire", {})] * 4)
