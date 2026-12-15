"""How a net settles a conflict is fixed when it is built, sent and drawn, so that two
nets that differ only there never run differently yet draw the same. Its tie-break and
its selector cannot be assigned once it is built (``test_engine_policies.py``). The
topology carries ``tie_break`` always and ``selector``, the selector's name, where the
net has one, each net its own. A drawing has one caption line under the net when it
departs from the default: ``ties: last declared``, ``ties: round robin``, or
``selector: <name>`` alone, the tie-break being then unused; a subnet place's box
carries its subnet's line under its title.
"""

import json
import shutil
import subprocess

import pytest

from petritype import Arcs, Net, NetOperations, Place, Selectors, SubnetPlace, Transition, petri_net
from petritype.core.events import Port
from petritype.runner.translate import Topologies
from tests.test_runner_owner import Harness, result

pytest.importorskip("rustworkx")
from petritype.plotting.rustworkx_graph import RustworkxGraph  # noqa: E402
from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz  # noqa: E402

construct = NetOperations.build


def keep(x: int) -> int:
    return x


def prefer_reject(names: list[str]) -> str:
    return "Reject" if "Reject" in names else names[0]


def desk(**settles) -> Net:
    """``In`` to ``Accept`` or ``Reject``, which conflict over its tokens."""
    return construct([
        Place("In", int, [1, 2], port=True), Place("Accepted", int), Place("Rejected", int),
        Transition("Accept", keep, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Accepted")]),
        Transition("Reject", keep, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Rejected")]),
    ], **settles)


SETTLINGS = {
    "first declared": ({}, "first_declared", None, None),
    "last declared": ({"tie_break": "last_declared"}, "last_declared", None, "ties: last declared"),
    "round robin": ({"tie_break": "round_robin"}, "round_robin", None, "ties: round robin"),
    "a selector": (
        {"transition_selector": Selectors.function(prefer_reject)}, "first_declared", "prefer_reject",
        "selector: prefer_reject",
    ),
    "a selector beside round robin": (
        {"tie_break": "round_robin", "transition_selector": Selectors.function(prefer_reject)}, "round_robin",
        "prefer_reject", "selector: prefer_reject",
    ),
}


@pytest.mark.parametrize("settling", SETTLINGS)
def test_the_topology_carries_the_tie_break_always_and_the_selector_where_there_is_one(settling):
    settles, tie_break, selector, _caption = SETTLINGS[settling]
    sent = Topologies.of(desk(**settles)).model_dump(mode="json", exclude_none=True)
    assert sent["tie_break"] == tie_break
    assert sent.get("selector") == selector and ("selector" in sent) is (selector is not None)


@pytest.mark.parametrize("settling", SETTLINGS)
def test_a_caption_line_under_the_net_only_where_it_departs_from_the_default(settling):
    settles, _tie_break, _selector, caption = SETTLINGS[settling]
    net = desk(**settles)
    assert NodeLabel.net_caption(net) == caption
    source = RustworkxToGraphviz.dot_source(
        RustworkxGraph.from_net(net), *RustworkxToGraphviz.activation_coloured_attr_functions(net),
    )
    head = source.split("\n")[:3]
    if caption is None:
        assert not any(line.startswith(("label=", "labelloc=")) for line in source.split("\n"))
    else:
        assert f'label="{caption}" ;' in head and "labelloc=b ;" in head


def test_a_label_of_the_programs_own_wins_over_the_caption():
    net = desk(tie_break="round_robin")
    source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), graph_attr={"label": '"Mine"'})
    assert 'label="Mine" ;' in source and "ties: round robin" not in source


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
def test_graphviz_draws_the_caption_under_the_net():
    net = desk(transition_selector=Selectors.function(prefer_reject))
    source = RustworkxToGraphviz.dot_source(
        RustworkxGraph.from_net(net), *RustworkxToGraphviz.activation_coloured_attr_functions(net),
    )
    drawn = json.loads(subprocess.run(["dot", "-Tjson"], input=source.encode(), capture_output=True, check=True).stdout)
    assert drawn["label"] == "selector: prefer_reject" and drawn["labelloc"] == "b"


def office(inner_settles: dict) -> Net:
    """A net whose subnet place ``Desk`` holds a desk settled by ``inner_settles``."""
    return construct([
        Place("Post", int, [3]),
        SubnetPlace("Desk", desk(**inner_settles)),
        Transition("Hand In", keep, inputs=[Arcs.take("x", "Post")], outputs=[Arcs.output("y", Port("Desk", "In"))]),
    ], tie_break="last_declared")


@pytest.mark.parametrize("settling", SETTLINGS)
def test_a_subnet_place_carries_its_subnets_line_under_its_title(settling):
    settles, _tie_break, _selector, caption = SETTLINGS[settling]
    place = office(settles).place_named("Desk")
    assert isinstance(place, SubnetPlace)
    title = NodeLabel.subnet_place(place).split("|")[0]
    assert title == "{Desk" + ("" if caption is None else "\\n" + caption)


@petri_net(name="office")
def office_net() -> Net:
    return office({"transition_selector": Selectors.function(prefer_reject)})


@pytest.mark.asyncio
async def test_a_net_inside_a_net_carries_its_own():
    harness = Harness(office_net)
    await harness.loaded("office")
    outer = result(await harness.send("get_state"))["topology"]
    inner = result(await harness.send("get_state", {"path": [{"place": "Desk"}]}))["topology"]
    assert (outer["tie_break"], "selector" in outer) == ("last_declared", False)
    assert (inner["tie_break"], inner["selector"]) == ("first_declared", "prefer_reject")
