"""Writes of a quantitative place asked for over the wire (PROTOCOL.md §3, §6.4, §6.6, §12.5):
``inject`` with an amount adds it, ``remove_amount`` takes it away and ``set_amount`` sets the number,
each done whole or refused with every reason; what a control's press may write there; a launch value
for no function; and a net with such a place, saved and sent as a token."""

import asyncio
import json
from typing import Any

import pytest

from petritype import (
    AddAmount, Arcs, ControlSpec, Extend, InputArc, Launch, Net, NestedNets, NetOperations, Place, QuantitativePlace, Remove,
    RemoveAmount, SetAmount, SubnetPlace, Templates, Transition, petri_net,
)
from petritype.core.events import Port
from petritype.runner import protocol as wire
from tests.test_runner_owner import Harness, methods, result
from tests.test_runner_process import Runner


def move(name: str, *arcs: Any, function: Any = None, **declared: Any) -> Transition:
    return Transition(
        name, function, inputs=[arc for arc in arcs if isinstance(arc, InputArc)],
        outputs=[arc for arc in arcs if not isinstance(arc, InputArc)], **{"auto_concurrency": 9, **declared},
    )


def waiting(name: str, *arcs: Any, **declared: Any) -> Transition:
    return move(name, *arcs, waits_for_launch=True, **declared)


def pressing(command: Any) -> ControlSpec:
    return ControlSpec(label="Press", node="", kind="button", to_command=lambda _: command)


@petri_net(name="works", controls={
    "fill": pressing(AddAmount("Tank", 1)), "overfill": pressing(AddAmount("Tank", 99)), "take": pressing(RemoveAmount("Till", 3)),
    "set": pressing(SetAmount("Till", 7)), "words": pressing(AddAmount("Tank", "lots")), "nowhere": pressing(AddAmount("Sea", 1)),
    "slips": pressing(AddAmount("Orders", 1)), "put": pressing(Extend("Tank", [1])), "drop": pressing(Remove("Tank", 1)),
    "hand": pressing(Launch("Dole", value=3)),
})
def works() -> Net:
    return NetOperations.build([
        QuantitativePlace("Tank", "real", 1.5, capacity=4, minimum=1, absolute_tolerance=0.01), QuantitativePlace("Till", "whole", 20),
        Place("Orders", str), waiting("Look", Arcs.read("till", "Till", amount=18), function=lambda till: None),
        move("Pay", Arcs.take("till", "Till", amount=5)), waiting("Dole", Arcs.take("till", "Till", amount=1)),
    ], exposed=True)


def asked(build: Any, *requests: tuple) -> list[list]:
    """The lines a runner answers each of ``requests`` with, the net of ``build`` loaded."""
    async def ask() -> list[list]:
        harness = Harness(build)
        lines = await harness.send("load", {"net": build.__name__})
        assert "result" in lines[-1], lines
        return [await harness.send(method, dict(*params)) for method, *params in requests]
    return json.loads(json.dumps(asyncio.run(ask()), allow_nan=False))


def error(lines: list) -> dict:
    [line] = lines
    assert "error" in line, lines
    assert wire.Lines.error(line["id"], wire.ErrorCode(line["error"]["code"]), line["error"]["message"],
                            line["error"].get("data")) == line
    return line["error"]


LOOK = ("fire", {"transition": "Look"})


# --- a write that is done ---


@pytest.mark.parametrize("method, params, status, told, amount", [
    ("inject", {"place": "Tank", "amount": 0.5}, "injected", ["amount_added"], 2.0),
    ("inject", {"place": "Tank", "amount": 2}, "injected", ["amount_added"], 3.5),
    ("remove_amount", {"place": "Tank", "amount": 0.25}, "removed", ["amount_removed"], 1.25),
    ("set_amount", {"place": "Tank", "amount": 3}, "set", ["amount_removed", "amount_added"], 3.0),
    ("remove_amount", {"place": "Till", "amount": 5}, "removed", ["amount_removed"], 15),
])
def test_an_amount_is_added_removed_or_set_from_outside(method, params, status, told, amount):
    lines, read = asked(works, (method, params), ("get_state", {}))
    assert [each for each in methods(lines) if each.startswith("amount")] == told
    assert result(lines) == {"status": status, "marking_stamp": len(told), "running": False, "running_stamp": 0}
    now = result(read)["marking"]["places"][params["place"]]["amount"]
    assert json.dumps(now) == json.dumps(amount)


def test_an_amount_is_read_as_the_real_nearest_to_its_text():
    """As JavaScript writes 1.2345678901234568e+20, in digits that no real holds exactly."""
    def sea() -> Net:
        return NetOperations.build([QuantitativePlace("Sea", "real")], exposed=True)

    lines, _added = asked(sea, ("inject", {"place": "Sea", "amount": json.loads("123456789012345680000")}), ("get_state", {}))
    assert repr([line["params"]["amount"] for line in lines if line.get("method") == "amount_added"]) == "[1.2345678901234568e+20]"


def test_a_write_takes_its_number_among_a_viewers_requests():
    for method, amount in (("inject", 0.5), ("remove_amount", 0.5), ("set_amount", 2)):
        request = {"place": "Tank", "amount": amount, "viewer": "anna", "request_number": 4}
        _done, again = asked(works, (method, request), (method, {**request, "request_number": 3}))
        assert error(again)["code"] == "overtaken"


# --- a write that is refused ---


@pytest.mark.parametrize("method, params, code, why", [
    ("inject", {"place": "Tank", "amount": 3}, "place_full", "an inject at place 'Tank' is refused: place 'Tank' has a capacity of 4.0"),
    ("remove_amount", {"place": "Tank", "amount": 1}, "below_minimum", "a remove_amount at place 'Tank' is refused: place 'Tank' keeps 1.0"),
    ("set_amount", {"place": "Tank", "amount": 0.5}, "below_minimum", "a set_amount at place 'Tank' is refused: "),
    ("set_amount", {"place": "Tank", "amount": 5}, "place_full", "5.0 is above it"),
    ("inject", {"place": "Tank", "amount": 0.005}, "within_tolerance", "an inject at place 'Tank' is refused: "),
    ("inject", {"place": "Tank", "amount": 0}, "invalid_params", "an inject at place 'Tank' is refused: "),
    ("inject", {"place": "Tank", "amount": -1.5}, "invalid_params", "above 0"),
    ("inject", {"place": "Tank", "amount": "1.5"}, "invalid_params", "is a str, not a real number"),
    ("inject", {"place": "Tank", "amount": True}, "invalid_params", "is a bool, not a real number"),
    ("remove_amount", {"place": "Till", "amount": 0.5}, "invalid_params", "a float, not a whole number"),
    ("set_amount", {"place": "Till", "amount": 2**63}, "invalid_params", "past the range of a whole number"),
    ("inject", {"place": "Tank"}, "invalid_params", "an inject at place 'Tank' needs an \"amount\""),
    ("set_amount", {"place": "Tank"}, "invalid_params", "a set_amount at place 'Tank' needs an \"amount\""),
    ("inject", {"place": "Tank", "token": 1}, "quantitative_place", "an inject at place 'Tank' is refused: place 'Tank' is a quantitative"),
    ("inject", {"place": "Tank", "token": 1, "amount": 1}, "quantitative_place", "which holds a number and no tokens"),
    ("inject", {"place": "Orders", "amount": 1}, "invalid_params", "place 'Orders' holds tokens and is no quantitative place, and an inject there needs a \"token\""),
    ("remove_amount", {"place": "Orders", "amount": 1}, "invalid_params", "place 'Orders' holds tokens and is no quantitative place"),
    ("inject", {"place": "Sea", "amount": 1}, "unknown_place", "no place named 'Sea'"),
    ("set_amount", {"place": "Tank", "port": "Tap", "amount": 1}, "unknown_place", "'Tank' is not a subnet place"),
    ("remove_amount", {"amount": 1}, "invalid_params", "needs a string 'place'"),
])
def test_a_write_that_cannot_be_done_says_why_and_changes_nothing(method, params, code, why):
    refused, read = asked(works, (method, params), ("get_state", {}))
    told = error(refused)
    assert told["code"] == code and why in told["message"], told
    assert "data" not in told and result(read)["marking_stamp"] == 0


def test_a_write_is_refused_while_a_firing_reads_what_it_would_leave_too_little_of():
    _look, removing, setting, taking = asked(
        works, LOOK, ("remove_amount", {"place": "Till", "amount": 3}), ("set_amount", {"place": "Till", "amount": 30}),
        ("fire", {"transition": "Pay"}),
    )
    assert [error(lines)["code"] for lines in (removing, setting, taking)] == ["amount_being_read"] * 3
    assert "a remove_amount at place 'Till' is refused: firings read 18 of the 20" in error(removing)["message"]
    assert error(taking)["message"].startswith("firing 'Pay' by name is refused: ")


def test_every_reason_is_told_at_once():
    """The definition's reason leads: the net takes nothing from outside but at a port."""
    def closed() -> Net:
        return NetOperations.build([
            QuantitativePlace("Till", "whole", 20, minimum=19), waiting("Look", Arcs.read("till", "Till", amount=18), function=lambda till: None),
        ])

    _look, removing = asked(closed, LOOK, ("remove_amount", {"place": "Till", "amount": 3}))
    told = error(removing)
    assert (told["code"], [each["code"] for each in told["data"]["also"]]) == (
        "encapsulated_net", ["below_minimum", "amount_being_read"])
    assert told["message"].startswith("a remove_amount at place 'Till' of net 'closed' is refused: ")


def test_a_net_of_tokens_answers_an_inject_with_no_token_as_it_did():
    def slips() -> Net:
        return NetOperations.build([Place("Orders", str)], exposed=True)

    for params in (
        {"place": "Orders"}, {"place": "Orders", "amount": 1}, {"place": "Sea", "amount": 1},
        {"place": "Orders", "nested_id": "99"},
    ):
        assert error(asked(slips, ("inject", params))[0]) == {"code": "invalid_params", "message": 'inject needs a "token"'}


# --- at a port, and in a net inside ---


KEG = Port("Cellar", "Keg")


@petri_net(name="tavern", controls={"brew": pressing(AddAmount(KEG, 2)), "roll": pressing(Extend(KEG, [1]))})
def tavern() -> Net:
    cellar = NetOperations.build([QuantitativePlace("Keg", "whole", 5, capacity=9, port=True)], template="Cellar", exposed=True)
    return NetOperations.build([
        SubnetPlace("Cellar", cellar), waiting("Pour", Arcs.take("beer", KEG, amount=3)),
    ], exposed=True)


def test_an_amount_is_written_at_a_port_by_either_net():
    lines, inside, read = asked(
        tavern, ("inject", {"place": "Cellar", "port": "Keg", "amount": 2}),
        ("remove_amount", {"place": "Keg", "amount": 1, "path": [{"place": "Cellar"}]}), ("get_state", {}),
    )
    [added] = [line["params"] for line in lines if line.get("method") == "amount_added"]
    assert (added["place"], added["port"], added["subnet_marking_stamps"]) == ("Cellar", "Keg", {"Cellar": 1})
    [nested] = [line["params"] for line in inside if line.get("method") == "nested"]
    assert (nested["event"]["method"], nested["event"]["params"]["outer_marking_stamp"]) == ("amount_removed", 2)
    answer = result(inside)
    assert (answer["status"], answer["path"], "nested_id" in answer) == ("removed", [{"place": "Cellar"}], True)
    assert result(read)["marking"]["places"]["Cellar"]["ports"]["Keg"] == {"amount": 6, "out": 0, "coming": 0}


def test_a_subnet_a_firing_holds_takes_no_amount():
    _pour, writing = asked(
        tavern, ("fire", {"transition": "Pour"}), ("inject", {"place": "Cellar", "port": "Keg", "amount": 2}),
    )
    told = error(writing)
    assert told["code"] == "held_by_firing" and told["message"].startswith("an inject at port 'Keg' of subnet place 'Cellar' on net 'tavern' is refused: ")


def test_a_subnet_place_named_alone_takes_no_amount():
    told = error(asked(tavern, ("inject", {"place": "Cellar", "amount": 2}))[0])
    assert told["code"] == "invalid_params" and "is a subnet place" in told["message"]


# --- a control ---


@pytest.mark.parametrize("control, told", [
    ("fill", ["amount_added"]), ("take", ["amount_removed"]), ("set", ["amount_removed", "amount_added"]),
])
def test_a_press_writes_an_amount(control, told):
    [lines] = asked(works, ("press", {"control": control}))
    assert [each for each in methods(lines) if each.startswith("amount")] == told
    assert result(lines)["status"] == "pressed"


@pytest.mark.parametrize("control, code, why", [
    ("overfill", "place_full", "a press of 'overfill' is refused: place 'Tank' has a capacity"),
    ("words", "invalid_params", "a press of 'words' is refused: "), ("nowhere", "unknown_place", "the net has no place 'Sea'"),
    ("slips", "invalid_params", "a press of 'slips' is refused: place 'Orders' holds tokens and is no quantitative place"),
    ("put", "quantitative_place", "a press of 'put' is refused: place 'Tank' is a quantitative place"),
    ("drop", "quantitative_place", "a press of 'drop' is refused: place 'Tank' is a quantitative place"),
])
def test_a_press_is_refused_as_a_request_is(control, code, why):
    told = error(asked(works, ("press", {"control": control}))[0])
    assert told["code"] == code and why in told["message"], told


def test_a_press_writes_at_a_port_and_names_it_where_it_is_refused():
    brewing, _pour, held, rolling = asked(
        tavern, ("press", {"control": "brew"}), ("fire", {"transition": "Pour"}), ("press", {"control": "brew"}),
        ("press", {"control": "roll"}),
    )
    assert "amount_added" in methods(brewing)
    assert error(held)["code"] == "held_by_firing"
    assert error(held)["message"].startswith("a press of 'brew' at port 'Keg' of subnet place 'Cellar'")
    assert error(rolling)["code"] == "quantitative_place"


# --- a launch value ---


@pytest.mark.parametrize("request_", [
    ("launch", {"transition": "Dole", "value": 3}), ("launch", {"firing": 1, "value": 3}), ("press", {"control": "hand"}),
])
def test_a_launch_hands_no_value_where_there_is_no_function_to_hand_it_to(request_):
    _look, refused, launching = asked(works, ("fire", {"transition": "Dole"}), request_, ("launch", {"transition": "Dole"}))
    told = error(refused)
    assert told["code"] == "invalid_params" and "transition 'Dole' has no transition function to hand it to" in told["message"]
    assert "landed" in methods(launching), "the reservation stands"


# --- a net with such a place, as a token ---


TEMPLATE = "a cellar with a keg"


@pytest.fixture
def cellars():
    Templates.register(TEMPLATE, lambda: NetOperations.build([
        QuantitativePlace("Keg", "real", 1.5), QuantitativePlace("Till", "whole", 20), Place("Rats", str),
    ], exposed=True))
    yield
    Templates.forget(TEMPLATE)


def street() -> Net:
    return NetOperations.build([Place("Cellars", Net, [Templates.build(TEMPLATE)], nested=True)], exposed=True)


def test_a_net_that_holds_an_amount_is_read_and_sent_back_as_a_token(cellars):
    async def there_and_back() -> tuple[Any, Any]:
        harness = Harness(street)
        await harness.send("load", {"net": "street"})
        path = [{"place": "Cellars", "token": "1", "net": ""}]
        done = result(await harness.send("inject", {"place": "Keg", "amount": 0.1, "path": path}))
        assert (done["status"], done["marking_stamp"], harness.owner.marking_stamp) == ("injected", 1, 0)
        saved = result(await harness.send("get_token", {"id": "1"}))["value"]
        again = json.loads(json.dumps(saved))
        sent = result(await harness.send("inject", {"place": "Cellars", "token": again}))
        return saved, result(await harness.send("get_token", {"id": sent["id"]}))["value"]

    saved, back = asyncio.run(there_and_back())
    assert json.dumps(saved["marking"]) == json.dumps({"Keg": 1.6, "Till": 20, "Rats": []}) and back["marking"] == saved["marking"]


@pytest.mark.parametrize("text, number", [("2", 2.0), ("123456789012345680000", 1.2345678901234568e20), ("-0", 0.0)])
def test_a_saved_real_is_read_as_the_number_nearest_to_its_text(cellars, text, number):
    """As JavaScript writes 1.2345678901234568e+20, in digits that no real holds exactly."""
    async def send() -> float:
        harness = Harness(street)
        await harness.send("load", {"net": "street"})
        saved = result(await harness.send("get_token", {"id": "1"}))["value"]
        saved["marking"]["Keg"] = json.loads(text)
        sent = result(await harness.send("inject", {"place": "Cellars", "token": saved}))
        [cellar] = [token for token, i in zip(harness.owner._loaded.outer.net.place("Cellars").tokens,
                                              harness.owner._loaded.outer.net.place("Cellars").token_ids) if str(i) == sent["id"]]
        return NestedNets.level(cellar, "Keg").amount

    assert repr(asyncio.run(send())) == repr(number)


def test_a_token_whose_net_an_arc_reaches_an_amount_in_is_no_token_for_the_place(cellars):
    def yard() -> Net:
        return NetOperations.build([
            Place("Cellars", Net, nested=True),
            move("Stock", Arcs.take("cellar", "Cellars", reaches=["Keg"]), function=lambda cellar: None, inline=True),
        ], exposed=True)

    async def send() -> dict:
        harness = Harness(yard)
        await harness.send("load", {"net": "yard"})
        saved = json.loads(json.dumps(wire_form()))
        return (await harness.send("inject", {"place": "Cellars", "token": saved}))[-1]["error"]

    told = asyncio.run(send())
    assert told["code"] == "invalid_token" and "a quantitative place" in told["message"]


def wire_form() -> Any:
    from petritype import NetJson
    return NetJson.save(Templates.build(TEMPLATE))


# --- through a process, over its pipes ---


def test_a_process_serves_a_net_of_amounts_and_writes_a_real_as_its_shortest_text():
    """However a request spells a real, it goes out in the fewest digits that read back the same."""
    runner = Runner("--module", "runner_net_of_amounts")
    try:
        assert "result" in runner.request("load", {"net": "tank"})[-1]
        for spelt in ("1e-1", "0.100"):
            runner.send_raw(
                b'{"id": "x' + spelt.encode() + b'", "method": "inject", "params": {"place": "Tank", "amount": '
                + spelt.encode() + b"}}\n"
            )
            added = runner.answer(f"x{spelt}")
            assert [line["params"]["amount"] for line in added if line.get("method") == "amount_added"] == [0.1]
        [firing] = runner.request("fire")[-1]["result"]["firings"]
        assert firing["status"] == "landed"
        places = runner.request("get_state")[-1]["result"]["marking"]["places"]
        assert places == {"Tank": {"amount": 0.7000000000000002, "out": 0.0, "coming": 0.0}, "Drain": {"amount": 1.0, "out": 0.0}}
        runner.request("shutdown")
        assert runner.finish() == 0
        assert sum(b'"amount_added"' in line and b'"amount": 0.1,' in line for line in runner.raw) == 2
    finally:
        runner.kill()
