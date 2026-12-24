"""What a transition hands its transition function beside its tokens, the net's
parameters and its firing is a constant: plain data JSON can hold, fixed when the
net is built, so that the definition says all a transition function is handed.
``None``, ``True`` and ``False``, a whole number, a finite number with a fraction,
a string, and lists and dicts with string keys of these, each of exactly these
types. Anything else is refused when the transition is built, with an error that
names the transition and the constant."""

import asyncio
import enum
import math
import threading

import pytest
from pydantic import ValidationError

from petritype import Arcs, NetOperations, Place, Transition
from firing_helpers import fire_and_land


class Colour(enum.Enum):
    RED = "red"


class Shade(str):
    """A string of a type of its own."""


def keyed(x: int, **constants) -> int:
    return x


ACCEPTED = {
    "none": None,
    "booleans": True,
    "a whole number": 10 ** 30,
    "a number with a fraction": -2.5,
    "a string": "kiln",
    "nested lists and dicts": {"a": [1, 2.0, "three", None, {"b": [False]}], "c": {}},
}


@pytest.mark.parametrize("name", ACCEPTED)
def test_plain_data_is_handed_to_the_transition_function_as_it_was_given(name):
    handed: list = []

    def function(x: int, value) -> int:
        handed.append(value)
        return x

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", function, kwargs={"value": ACCEPTED[name]},
                   inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])
    asyncio.run(fire_and_land(net))
    assert handed == [ACCEPTED[name]]


def holding_itself() -> list:
    loop: list = []
    loop.append(loop)
    return loop


REFUSED = {
    "a tuple": ((1, 2), "(1, 2), of type tuple"),
    "a set": ({1}, "{1}, of type set"),
    "an object": (object(), "of type object"),
    "a function": (keyed, "of type function"),
    "a lock": (threading.Lock(), "of type lock"),
    "an enumeration's member": (Colour.RED, "of type Colour"),
    "a subclass of a string": (Shade("grey"), "of type Shade"),
    "not a number": (math.nan, "nan, which JSON cannot hold"),
    "an infinity": (math.inf, "inf, which JSON cannot hold"),
    "a key that is no string": ({1: "one"}, "a dict with the key 1, which is no string"),
    "one deep inside": ({"a": [1, {"b": (2,)}]}, "(2,), of type tuple"),
    "a list that holds itself": (holding_itself(), "a list or a dict that holds itself"),
}


@pytest.mark.parametrize("name", REFUSED)
def test_anything_else_is_refused_when_the_transition_is_built_naming_it_and_the_transition(name):
    value, said = REFUSED[name]
    with pytest.raises(ValidationError) as refused:
        Transition("Work", keyed, kwargs={"knob": value}, inputs=[Arcs.take("x", "In")])
    message = str(refused.value)
    assert "the constant 'knob' of transition 'Work'" in message and said in message
