"""A press whose value its control cannot have is refused, by the library's own
``apply_control`` for the reason the protocol runner's ``press`` gives
(PROTOCOL.md §6.6), before the control's function is asked anything."""

import asyncio
import math

import pytest

from petritype import (
    Arcs, ControlSpec, ControlValueError, HeldByFiringError, Net, NetOperations, PetritypeError, Place, RunContext,
    Transition, apply_control, petri_net,
)
from tests.test_runner_owner import Harness

pytestmark = pytest.mark.asyncio

KINDS = {
    "button": {}, "toggle": {}, "slider": {"start": 0, "stop": 10}, "select": {"options": ["red", "green"]}, "text": {},
}

UNFIT = [
    ("button", 5, "a button takes no value"),
    ("toggle", 5, "a toggle's value is true or false, not 5"),
    ("toggle", "on", 'a toggle\'s value is true or false, not "on"'),
    ("toggle", None, "a toggle control needs a value"),
    ("slider", 11, "11 is outside the slider's range 0..10"),
    ("slider", -0.5, "-0.5 is outside the slider's range 0..10"),
    ("slider", True, "a slider's value is a number, not true"),
    ("slider", "3", 'a slider\'s value is a number, not "3"'),
    ("slider", None, "a slider control needs a value"),
    ("select", "blue", '"blue" is not one of the options ["red", "green"]'),
    ("select", 1, '1 is not one of the options ["red", "green"]'),
    ("select", None, "a select control needs a value"),
    ("text", 3, "a text's value is a string, not 3"),
    ("text", None, "a text control needs a value"),
]


def paint(tin: str) -> str:
    return tin


def shop() -> Net:
    return NetOperations.build([
        Place("Tins", str, port=True),
        Transition("Paint", paint, inputs=[Arcs.take("tin", "Tins")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", str),
    ])


def control(kind: str, asked: list) -> ControlSpec:
    return ControlSpec("Tins", kind, "Mix", asked.append, dict(KINDS[kind]))


@pytest.mark.parametrize("kind, value, why", UNFIT)
async def test_the_library_refuses_it_and_asks_the_control_nothing(kind, value, why):
    asked: list = []
    ctx = RunContext(net=shop(), inbox=asyncio.Queue())
    with pytest.raises(ControlValueError) as refused:
        apply_control(ctx, control(kind, asked), value)
    error = refused.value
    assert str(error) == f"pressing control 'Mix' is refused: {why}"
    assert (error.act, error.control, error.kind, error.value, error.why, error.also) == (
        "pressing control 'Mix'", "Mix", kind, value, why, (),
    )
    assert isinstance(error, PetritypeError) and isinstance(error, ValueError)
    assert asked == [] and ctx.inbox.empty()


@pytest.mark.parametrize("kind, value, why", UNFIT)
async def test_the_runner_refuses_it_for_the_same_reason(kind, value, why):
    asked: list = []
    ran = Harness(petri_net(name="shop", controls={"mix": control(kind, asked)})(shop))
    await ran.send("load", {"net": "shop"})
    [line] = await ran.send("press", {"control": "mix"} if value is None else {"control": "mix", "value": value})
    assert line["error"] == {"code": "invalid_params", "message": why}
    assert asked == []


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
async def test_a_slider_of_no_range_takes_no_number_that_is_not_finite(value):
    asked: list = []
    with pytest.raises(ControlValueError, match="a slider's value is a number, not"):
        apply_control(RunContext(net=shop()), ControlSpec("Tins", "slider", "Mix", asked.append), value)
    assert asked == []


@pytest.mark.parametrize("kind, value", [
    ("button", None), ("toggle", False), ("slider", 0), ("slider", 10.0), ("select", "red"), ("text", ""),
])
async def test_a_value_it_can_have_is_handed_to_its_function(kind, value):
    asked: list = []
    assert apply_control(RunContext(net=shop()), control(kind, asked), value) is None
    assert asked == [value]


async def test_a_press_refused_for_its_value_and_for_the_firing_that_holds_the_net_tells_both():
    asked: list = []

    def look(yard):
        return yard

    inner = NetOperations.build([
        Place("In", str, port=True), Transition("Go", paint, inputs=[Arcs.take("tin", "In")],
                                                outputs=[Arcs.output("out", "End")]), Place("End", str),
    ])
    outer = NetOperations.build([
        Place("Yard", Net, [inner], nested=True),
        Transition("Look", look, inputs=[Arcs.take("yard", "Yard")], outputs=[Arcs.output("out", "Yard2", passes_on="yard")],
                   waits_for_launch=True),
        Place("Yard2", Net, nested=True),
    ])
    await NetOperations.fire(outer, "Look")
    with pytest.raises(ControlValueError) as refused:
        apply_control(RunContext(net=inner), control("toggle", asked), 5)
    assert asked == []
    [held] = refused.value.also
    assert isinstance(held, HeldByFiringError)
    assert held.act == "pressing control 'Mix'"
    assert str(refused.value).startswith(
        "pressing control 'Mix' is refused: a toggle's value is true or false, not 5; also, firing 1 of transition 'Look' "
    )
