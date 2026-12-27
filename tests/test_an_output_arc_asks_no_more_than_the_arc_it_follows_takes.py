"""An output arc, or a reach, whose number follows an input arc of all with an ``at_most`` may not
ask for more than that arc ever takes: every firing would fail (``rules/arcs.md`` 22)."""

import re
from typing import Any, Optional

import pytest

from petritype import Arcs, Net, NetOperations, Parameter, PetritypeError, Place, Results, Transition
from petritype.core.net_components import NetParams


def load(cases: list[int]) -> Results:
    return Results(vans=list(cases))


def loading(most: Any, params: Optional[dict] = None, **follows: Any) -> Net:
    """``Load`` takes at most ``most`` cases, and its output arc declares ``follows``."""
    return NetOperations.build([
        Place("Shelf", int, [1, 2, 3]), Place("Vans", int),
        Transition("Load", load, inline=True, inputs=[Arcs.take("cases", "Shelf", list_of="all", at_most=most)],
                   outputs=[Arcs.output("vans", "Vans", **follows)]),
    ], params=params)


NEW = {"at_least": 5, "at_most": Arcs.as_many_as("cases")}
SAID = "output arc 'vans' of transition 'Load' declares 5..as many as cases"
WHY = "and input arc 'cases' takes at most 3: a least above its most, so no firing can keep to it"


@pytest.mark.parametrize("follows, said", [
    (NEW, SAID), ({"at_least": 5, "passes_on": "cases"}, SAID),
    ({"count": 5, "passes_on": "cases"}, "output arc 'vans' of transition 'Load' declares 5"),
])
def test_a_least_above_the_most_of_the_arc_of_all_it_follows_is_refused(follows, said):
    with pytest.raises(ValueError, match=re.escape(f"{said}, {WHY}")):
        loading(3, **follows)
    loading(5, **follows)


def test_a_reach_whose_least_is_above_the_most_of_the_arc_of_all_it_follows_is_refused():
    with pytest.raises(ValueError, match=re.escape(
        "the reach of 'Hold' on input arc 'van' of transition 'Load' declares 5..as many as cases, " + WHY,
    )):
        Transition("Load", load, inputs=[
            Arcs.take("cases", "Shelf", list_of="all", at_most=3), Arcs.take("van", "Yard", reaches=[Arcs.reach("Hold", **NEW)]),
        ])


def test_where_the_most_is_a_net_parameter_the_net_is_refused_and_so_is_a_set_that_would_cause_it():
    with pytest.raises(ValueError, match=re.escape(f"{SAID}, {WHY}")):
        loading(Parameter("load"), {"load": 3}, **NEW)
    net = loading(Parameter("load"), {"load": 6}, **NEW)
    with pytest.raises(PetritypeError, match=re.escape(f"setting parameter 'load' is refused: {SAID}, {WHY}")):
        NetParams.set(net, "load", 3)
    assert net.params["load"] == 6
    NetParams.set(net, "load", 5)


def test_a_parameter_that_holds_no_such_most_is_told_as_that_alone():
    with pytest.raises(ValueError) as refused:
        loading(Parameter("load"), {"load": 0}, **NEW)
    assert "an at_most is a whole number, 1 or more" in str(refused.value) and "keep to it" not in str(refused.value)


def test_a_reach_is_judged_by_the_parameter_too():
    def fill(cases: list[int], van: Net) -> None:
        return None

    with pytest.raises(ValueError, match=re.escape(
        "the reach of 'Hold' on input arc 'van' of transition 'Load' declares 5..as many as cases, " + WHY,
    )):
        inner = NetOperations.build([Place("Hold", int, port=True)])
        NetOperations.build([
            Place("Shelf", int), Place("Yard", Net, [inner], nested=True),
            Transition("Load", fill, inputs=[
                Arcs.take("cases", "Shelf", list_of="all", at_most=Parameter("load")),
                Arcs.take("van", "Yard", reaches=[Arcs.reach("Hold", **NEW)]),
            ]),
        ], params={"load": 3})
