"""A designer's wait between tries is named as any designer's function of a net is
(``rules/nets-and-tokens.md`` 15): its name stands for one function among the net's
filters, guards, priorities, selector, timings, deadlines, waits, placement functions
and binding functions, and a net where it stands for two is refused as it is built."""

import datetime
import re
from typing import Any

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, Net, NetOperations, Place, Placement, Placements, Priorities,
    Selectors, Timing, Timings, Transition,
)


def soon(start: datetime.datetime, number: int) -> datetime.datetime:
    return start


def later(start: datetime.datetime, number: int) -> datetime.datetime:
    return start + number * datetime.timedelta(seconds=1)


def keep(x: int) -> int:
    return x


def all_of_them(xs: list[int]) -> int:
    return len(xs)


def chosen(xs: Candidates[int]) -> dict[str, list[int]]:
    return {"xs": list(xs)}


def take() -> Any:
    return Arcs.take("x", "In")


def built(wait: Timing, other: dict[str, Any], net: dict[str, Any]) -> Net:
    """``Charge``, of two tries with ``wait`` between them, beside ``Other``, declaring ``other``."""
    return NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition(
            "Charge", keep, inputs=[take()], outputs=[Arcs.output("y", "Out")], tries=2, wait_between_tries=wait,
        ),
        Transition(**{
            "name": "Other", "function": keep, "inputs": [take()], "outputs": [Arcs.output("y", "Out")], **other,
        }),
    ], **net)


OTHERS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "wait": ({"tries": 2, "wait_between_tries": Timings.wait_function(later, name="w")}, {}),
    "the net's wait": ({"tries": 2}, {"wait_between_tries": Timings.wait_function(later, name="w")}),
    "timing": ({"timing": Timings.function(lambda start: start, name="w")}, {}),
    "deadline": ({"net_time_deadline": Timings.function(lambda start: start, name="w")}, {}),
    "priority": ({"priority": Priorities.function(lambda x: 1.0, name="w")}, {}),
    "placement function": ({
        "placement_function": Placements.function(lambda returned: Placement([("y", returned)]), name="w"),
    }, {}),
    "binding function": ({
        "function": all_of_them, "inputs": [Arcs.take("xs", "In", list_of="all")],
        "binding_function": BindingFunctions.function(chosen, name="w"),
    }, {}),
    "guard": ({"guard": Guards.function(lambda x: True, name="w")}, {}),
    "filter": ({"inputs": [Arcs.take("x", "In", filter=Filters.function(lambda x: True, name="w"))]}, {}),
    "selector": ({}, {"transition_selector": Selectors.function(lambda names: names[0], name="w")}),
}


@pytest.mark.parametrize("other", OTHERS)
def test_a_wait_named_as_another_function_of_the_net_is_refused_when_built(other):
    with pytest.raises(ValueError, match="named 'w', as a function of .* is, but is another function; .* name the two apart"):
        built(Timings.wait_function(soon, name="w"), *OTHERS[other])


def test_the_refusal_names_the_two_waits():
    with pytest.raises(ValueError, match=re.escape(
        "the wait between tries of transition 'Other' is named 'w', as a function of the wait between tries of "
        "transition 'Charge' is, but is another function; a name names one function in a net, among its filters, "
        "guards, priorities, selector, timings, deadlines, waits between tries, placement functions and binding "
        "functions: name the two apart"
    )):
        built(Timings.wait_function(soon, name="w"), *OTHERS["wait"])


def test_one_function_may_be_the_wait_of_two_transitions_and_of_the_net():
    wait = Timings.wait_function(soon)
    net = built(wait, {"tries": 2, "wait_between_tries": Timings.wait_function(soon)}, {})
    assert len(net.transitions) == 2
    assert built(wait, {"tries": 2}, {"wait_between_tries": Timings.wait_function(soon)}).wait_between_tries is not None


def test_standard_waits_are_no_designer_s_function():
    assert built(Timings.doubling(datetime.timedelta(seconds=1)), {
        "tries": 2, "wait_between_tries": Timings.doubling(datetime.timedelta(seconds=2)),
    }, {}).transitions
