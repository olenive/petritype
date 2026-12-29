"""A ``ControlSpec``, a control-map and ``petri_net`` tell every fault of their own at once, in the
order given, each joined by ``; also, ``, as a net's parts do (rules/in-python.md 31)."""

from typing import Any

import pytest

from petritype import Arcs, ControlSpec, NetOperations, Place, Transition, petri_net
from petritype.runner.translate import Controls


def nothing(_value: Any) -> None:
    return None


def said(**fields: Any) -> str:
    given = {"node": "In", "kind": "button", "label": "Ring", "to_command": nothing, **fields}
    with pytest.raises(ValueError) as refused:
        ControlSpec(**given)
    return str(refused.value)


@pytest.mark.parametrize("fields, words", [
    ({"kind": "slider", "config": {"start": 10, "stop": 0, "step": 0}},
     "control 'Ring': a slider's start 10 is above its stop 0; also, a slider's step is above zero, not 0"),
    ({"kind": "slider", "config": {"value": "x", "start": True, "step": -1}},
     "control 'Ring': a slider's start is a finite number, not True; also, a slider's value is a finite number, not 'x'; "
     "also, a slider's step is above zero, not -1"),
    ({"kind": "text", "config": {"value": 1, "placeholder": 2}},
     "control 'Ring': a text's placeholder is a string, not 2; also, a text's value is a string, not 1"),
    ({"action": "explode", "to_command": 5, "node": None},
     "control 'Ring': node is the name of a place or a transition, or \"\" for none, not None; also, to_command is a "
     "function, not 5; also, action is one of inject, fire, switch, launch, cancel or None, not 'explode'"),
    ({"label": 5, "config": 1},
     "a control's label is a string, not 5; also, control 5: config is a dict, not 1"),
    ({"label": 5, "node": 6, "config": 1},
     "control 5: node is the name of a place or a transition, or \"\" for none, not 6; also, a control's label is a "
     "string, not 5; also, config is a dict, not 1"),
])
def test_a_control_tells_every_fault_in_the_order_of_its_fields(fields, words):
    assert said(**fields) == words


@pytest.mark.parametrize("fields, words", [
    ({"kind": "slider", "config": {"start": 10, "stop": 0, "value": 20}},
     "control 'Ring': a slider's start 10 is above its stop 0"),
    ({"kind": "select", "config": {"options": [], "value": "a"}},
     "control 'Ring': a select has at least one option in config['options'], not []"),
    ({"kind": "knob", "config": {"value": 3}},
     "control 'Ring': kind is one of button, toggle, slider, select, text, not 'knob'"),
])
def test_a_fault_that_follows_from_another_is_left_out(fields, words):
    assert said(**fields) == words


def test_a_control_map_tells_every_control_it_names_wrongly_and_the_net_its_own_faults():
    ring = ControlSpec.fire("Pass", "Pass")
    with pytest.raises(ValueError) as refused:
        petri_net(name="", mode="cron", controls={"": ring, "go": ring, "\ud83d": ring})
    assert str(refused.value) == (
        "a net is named by the empty string; a name holds at least one character; also, mode='cron' requires a schedule "
        "parameter; also, a control of net '' is named by the empty string; a name holds at least one character; also, a "
        "control of net '' is named '\\ud83d', which holds half a character"
    )


def test_a_control_map_read_beside_its_net_tells_every_fault():
    net = NetOperations.build([
        Place("In", int), Transition("Pass", lambda x: None, inputs=[Arcs.take("x", "In")]),
    ])
    controls = {
        "a": ControlSpec("Attic", "button", "A", nothing, {"kind": nothing}),
        "b": ControlSpec.fire("Pass", "B"),
        "c": ControlSpec.launch("Pass", "C"),
        "d": ControlSpec.cancel("Attic", "D"),
    }
    with pytest.raises(ValueError) as refused:
        Controls.wire(controls, net)
    first, *others = str(refused.value).split("; also, ")
    assert first.startswith("control 'a': config is not plain JSON: ") and isinstance(refused.value.__cause__, TypeError)
    assert others == [
        "control 'a' names 'Attic', no place or transition of the net",
        "control 'c' launches 'Pass', which is no transition of the net that waits for its launch; a launch control's node "
        "is a transition declared waits_for_launch",
        "control 'd' names 'Attic', no place or transition of the net",
    ]
