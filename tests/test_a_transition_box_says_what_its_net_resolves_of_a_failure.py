"""What a transition does when a firing of it fails is its own setting, else its net's
(rules/firing.md 24), and its box says what the net resolves, in the drawing made from a
net's graph and in the one that follows its firings alike: the tries with the wait between
them, and that a failure switches it off."""

import datetime
from typing import Any, Optional

import pytest

pytest.importorskip("rustworkx")

from petritype import Arcs, Net, NetOperations, Parameter, Place, Timings, Transition
from tests.test_the_transition_box_names_the_parameters_its_function_is_handed import drawn, plain

SECOND = datetime.timedelta(seconds=1)
OFF = "switched off when failed"


def kitchen(own: Optional[dict[str, Any]] = None, **nets: Any) -> Net:
    return NetOperations.build([
        Place("Orders", int, [1]),
        Transition("Cook", plain, inputs=[Arcs.take("order", "Orders")], inline=True, **(own or {})),
    ], params={"pause": 4 * SECOND}, **nets)


@pytest.mark.parametrize("own, nets, rows", [
    ({}, {}, []),
    ({}, {"tries": 3}, ["tries 3, waits 1s doubling"]),
    ({}, {"tries": 3, "wait_between_tries": Timings.after(30 * SECOND)}, ["tries 3, waits 30s"]),
    ({}, {"tries": 2, "wait_between_tries": Timings.after(Parameter("pause"))}, ["tries 2, waits <pause>"]),
    ({}, {"switched_off_when_failed": True}, [OFF]),
    ({"tries": 2}, {"tries": 5, "wait_between_tries": Timings.after(30 * SECOND), "switched_off_when_failed": True},
     ["tries 2, waits 30s", OFF]),
    ({"tries": 1, "switched_off_when_failed": False}, {"tries": 5, "switched_off_when_failed": True}, []),
    ({"tries": 4, "wait_between_tries": Timings.after(0 * SECOND), "switched_off_when_failed": True}, {},
     ["tries 4, at once", OFF]),
], ids=["nothing", "tries", "a wait", "a wait by a parameter", "the switch", "tries over the net's", "over both of the net's", "all its own"])
def test_the_box_says_what_the_net_resolves_in_both_drawings(
    own: dict[str, Any], nets: dict[str, Any], rows: list[str], monkeypatch: pytest.MonkeyPatch,
):
    for label, tooltip in drawn(kitchen(own, **nets), monkeypatch):
        assert label.split("\n") == ["Cook", *rows, "(plain)"]
        assert [line.split(": ")[0] for line in tooltip.split("\\n")] == ["Cook", *rows, "(plain)"]
