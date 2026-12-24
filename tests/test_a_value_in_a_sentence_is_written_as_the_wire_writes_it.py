"""A value of a net, of a request or of a saved form stands in a sentence for people as the
wire writes it, in JSON's words: ``true``, ``null``, ``"red"``. A name stands in single
quotes, and what a program hands a call of the library's in Python's words."""

import asyncio
import math
from datetime import datetime, timezone
from typing import Any

import pytest

from examples.arcs_on_empty_places.traffic_light import build_traffic_light, traffic_light
from petritype import (
    Arcs, Clock, Filters, NetJson, NetOperations, Parameter, Place, Timings, Transition, petri_net,
)
from petritype.core.characters import JsonWords
from petritype.core.serialisation import JsonForm, WrittenTimes
from petritype.runner import protocol as wire
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runner.translate import Topologies
from petritype.runtime import ControlSpec, SetParam

NINE = datetime(2026, 12, 24, 9, tzinfo=timezone.utc)


@pytest.mark.parametrize("value, words", [
    (True, "true"), (False, "false"), (None, "null"), (3, "3"), (2.5, "2.5"), ("red", '"red"'), ('a "b"', r'"a \"b\""'),
    ("Žofie", '"Žofie"'), ([True, None], "[true, null]"), ({"a": False}, '{"a": false}'),
    (math.nan, "nan"), ({1}, "{1}"), ("\ud800", r'"\ud800"'),
], ids=repr)
def test_a_value_is_in_json_s_words_and_in_python_s_where_json_has_none(value, words):
    assert JsonWords.of(value) == words


@pytest.mark.parametrize("value, words", [
    (True, "true"), (False, "false"), (3, "3"), (3.0, "3"), (2.5, "2.5"), ("parade", "parade"),
])
def test_the_traffic_light_notes_a_launch_value_as_the_wire_writes_it(value, words):
    async def go():
        net = build_traffic_light()
        await NetOperations.fire(net, "Hold")
        firing = await NetOperations.launch(net, "Hold", value=value, wait=True)
        assert firing.outcome is not None and firing.outcome.note == f"held for the {words}"
        assert list(net.place("Holds").tokens) == [f"held at red for the {words}"]
    asyncio.run(go())


def is_open(token: int) -> bool:
    return token > 0


def knob(kind: str, **config: Any) -> ControlSpec:
    return ControlSpec("", kind, kind, lambda value: SetParam("p", value), config=config)


@petri_net(name="desk", controls={
    "toggle": knob("toggle"), "slider": knob("slider", start=1, stop=4), "text": knob("text"),
    "select": knob("select", options=["a", "b"]),
})
def desk() -> Any:
    return NetOperations.build([
        Place("In", int, [1], keys={"open": is_open}, port=True),
        Transition("T", lambda n: None, inputs=[Arcs.take("n", "In")]),
    ], params={"p": None}, clock=Clock.simulated(NINE))


def refused(net: Any, method: str, params: dict[str, Any], *before: dict[str, Any]) -> str:
    """What the runner answers ``method`` with, ``net`` loaded."""
    async def go():
        owner = Owner(Registry.from_factories([net]))
        load = {"net": net._petri_net_config["name"], "clock": {"kind": "simulated", "start": "2026-12-24T09:00:00Z"}}
        await owner.handle({"id": "0", "method": "load", "params": load})
        return (await owner.handle({"id": "1", "method": method, "params": params})).lines[-1]["error"]["message"]
    return asyncio.run(go())


@pytest.mark.parametrize("method, params, said", [
    ("press", {"control": "toggle", "value": "on"}, "a toggle's value is true or false, not \"on\""),
    ("press", {"control": "slider", "value": True}, "a slider's value is a number, not true"),
    ("press", {"control": "slider", "value": 9}, "9 is outside the slider's range 1..4"),
    ("press", {"control": "select", "value": False}, "false is not one of the options [\"a\", \"b\"]"),
    ("press", {"control": "text", "value": [None]}, "a text's value is a string, not [null]"),
    ("launch", {"transition": "T", "value": [True]},
     "a launch hands its firing nothing, true or false, a finite number or a text, not [true]"),
    ("launch", {"firing": True}, "\"firing\" is a firing's id, a whole number, not true"),
    ("cancel", {"firing": False}, "\"firing\" is a firing's id, a whole number, not false"),
    ("step", {"viewer": "v", "request_number": True}, "not true"),
    ("advance", {"by": True}, "'by' is a number of seconds, 0 or more, not true"),
    ("advance", {"by": 1e300}, "'by' is too long: 1e+300 seconds"),
    ("advance", {"to": False}, "ISO 8601 in UTC such as \"2026-12-12T09:00:00.000Z\", not false"),
    ("advance", {"to": "1960-01-01T00:00:00Z"}, "is no earlier than 1970-01-01T00:00:00Z, not \"1960-01-01T00:00:00Z\""),
    ("load", {"net": "desk", "clock": {"kind": True}}, "a clock's 'kind' is \"real\" or \"simulated\", not true"),
    ("load", {"net": "desk", "threads": True}, "may use at once, not true"),
    ("inject", {"place": "In", "token": "1"}, "expected an integer, got \"1\""),
    ("inject", {"place": "In", "token": 1.5}, "expected an integer, got 1.5"),
])
def test_the_runner_s_refusals_say_a_request_s_value_so(method, params, said):
    assert said in refused(desk, method, params)


def test_a_clock_s_rate_and_a_timing_s_text_are_said_so():
    with pytest.raises(ValueError, match="a clock's rate is a number, 0 or more, not true"):
        Clock.simulated(NINE, True)
    with pytest.raises(ValueError, match="23:59:59, not \"25:00\""):
        Timings.daily_at("25:00", "+00:00")
    with pytest.raises(ValueError, match="less than a day, not \"[+]24:00\""):
        Timings.daily_at("09:00", "+24:00")


def test_a_parameter_a_filter_compares_and_a_malformed_switch_are_said_so():
    with pytest.raises(ValueError, match="with parameter 'p', which is null, NoneType"):
        NetOperations.build([
            Place("In", int, keys={"open": is_open}),
            Transition("T", lambda n: None, inputs=[Arcs.take("n", "In", filter=Filters.equal("open", Parameter("p")))]),
        ], params={"p": None})
    net = traffic_light()
    saved = {**NetJson.save(net), "switched_on": {"Go": None, "Change": True, "Hold": True}}
    with pytest.raises(ValueError, match="object of transition name to boolean, not null for 'Go'"):
        NetJson.load_into(net, saved)
    with pytest.raises(ValueError, match="not {\"landed\": null, \"failed\": 0} for 'Go'"):
        NetJson.load_into(net, {**NetJson.save(net), "counts": {"Go": {"landed": None, "failed": 0}}})


@pytest.mark.parametrize("read, said", [
    (lambda: JsonForm.decode(bool, "yes"), 'expected true or false, got "yes"'),
    (lambda: JsonForm.decode(float, "2.5"), 'expected a number, got "2.5"'),
    (lambda: JsonForm.decode(str, 2.5), "expected a string, got 2.5"),
    (lambda: WrittenTimes.length(True), "is a length, a number of seconds, 0 or more, not true"),
    (lambda: Filters.equal("open", [True]), "a finite number with a fraction, not [true]"),
    (lambda: transition(placement_function={"function": None}), "its name as 'function', not {\"function\": null}"),
    (lambda: transition(binding_function={"function": None}), "its name as 'function', not {\"function\": null}"),
    (lambda: transition(timing={"function": None}), "an object with a 'function', not {\"function\": null}"),
    (lambda: transition(timing={"function": "every", "length": True}),
     "the length of the timing 'every' is true, which does not fit it"),
    (lambda: arc(direction="in", does="inhibit", list_of="all"), "inhibits and has list_of \"all\""),
    (lambda: arc(direction="out", list_of="all"), "has list_of \"all\"; an output arc"),
])
def test_what_a_reader_refuses_of_a_token_a_filter_and_a_topology_is_said_so(read, said):
    with pytest.raises(ValueError) as refused_:
        read()
    assert said in str(refused_.value)


def transition(**given: Any) -> Any:
    [declared] = Topologies.of(desk()).transitions
    return wire.TopologyTransition.model_validate({**declared.model_dump(exclude_none=True), **given})


def arc(**given: Any) -> Any:
    return wire.Arc.model_validate({"transition": "T", "place": "In", "name": "n", **given})
