"""An output arc that leaves its amount to the transition function may require its limits to be
checked again as the firing lands (``recheck_limits_when_landing``): the amount is then within
the limits the firing began with and within those as it lands, or the firing fails. The option is
refused where neither limit is a net parameter, drawn at the arc and told on the wire
(rules/quantitative-places.md)."""

import re
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Net, NestedNets, NetOperations, Parameter, Place, QuantitativePlace, Results, Transition,
)
from petritype.core.net_components import NetParams

LOAD, FEW = Parameter("load"), Parameter("few")


def dissolving(
    gives: Any = 0.5, params: Optional[dict] = None, *, least: Any = FEW, most: Any = LOAD, capacity: Optional[float] = 5,
    recheck: bool = True, **declared: Any,
) -> Net:
    """``Dissolve`` waits for its launch and puts ``gives`` into ``Water``."""
    return NetOperations.build([
        QuantitativePlace("Water", "real", capacity=capacity, port=True),
        Transition("Dissolve", lambda: Results(dissolved=gives), **{"waits_for_launch": True, "inline": True, **declared}, outputs=[
            Arcs.output("dissolved", "Water", at_least=least, at_most=most, recheck_limits_when_landing=recheck),
        ]),
    ], params={"load": 2.0, "few": 0.0} if params is None else params, exposed=True)


async def launched_after(net: Net, **limits: float) -> Optional[str]:
    """Reserve a firing, set ``limits``, and launch it: ``None`` once it has landed, or why it failed."""
    await NetOperations.fire(net, "Dissolve")
    for name, value in limits.items():
        NetParams.set(net, name, value)
    firing = await NetOperations.launch(net, "Dissolve")
    assert firing is not None and firing.outcome is not None
    level = NestedNets.level(net, "Water")
    assert level.coming == 0.0 and (level.amount == 0.0 or firing.outcome.landed)
    return None if firing.outcome.landed else str(firing.outcome.error)


# --- a firing ---


@pytest.mark.asyncio
@pytest.mark.parametrize("began, gives, limits, first, later, passed", [
    ({}, 1.5, {"load": 1.0}, "0.0..2.0", "0.0..1.0", "above the at_most 1.0 set meanwhile"),
    ({}, 0.5, {"few": 1.0}, "0.0..2.0", "1.0..2.0", "below the at_least 1.0 set meanwhile"),
    ({}, 2.5, {"load": 3.0}, "0.0..2.0", "0.0..3.0", "above the at_most 2.0 it began with"),
    ({"few": 1.0}, 0.5, {"few": 0.0}, "1.0..2.0", "0.0..2.0", "below the at_least 1.0 it began with"),
    ({}, 2.5, {"load": 1.0}, "0.0..2.0", "0.0..1.0", "above the at_most 2.0 it began with and above the at_most 1.0 set meanwhile"),
    ({"few": 1.0}, 0.5, {"few": 0.0, "load": 0.25}, "1.0..2.0", "0.0..0.25",
     "below the at_least 1.0 it began with and above the at_most 0.25 set meanwhile"),
    ({}, 2.5, {"few": 1.0}, "0.0..2.0", "1.0..2.0", "above the at_most 2.0"),
    ({}, None, {"few": 1.0}, "0.0..2.0", "1.0..2.0", "below the at_least 1.0 set meanwhile"),
])
async def test_an_amount_outside_either_limits_fails_the_firing_which_says_which_it_passed(
    began, gives, limits, first, later, passed,
):
    refused = await launched_after(dissolving(gives, {"load": 2.0, "few": 0.0, **began}), **limits)
    assert refused is not None and (
        f"output arc 'dissolved' to place 'Water' declared {first} as this firing began and declares {later} as it lands, and "
        f"this firing gave {'nothing' if gives is None else gives} along it, {passed}: with recheck_limits_when_landing an "
        f"amount is within both"
    ) in refused


@pytest.mark.asyncio
@pytest.mark.parametrize("gives, limits", [(1.0, {"load": 1.0}), (0.5, {"load": 3.0}), (1.5, {"few": 1.0}), (2.0, {})])
async def test_an_amount_within_both_lands(gives, limits):
    assert await launched_after(dissolving(gives), **limits) is None


@pytest.mark.asyncio
async def test_a_firing_whose_limits_stand_as_they_were_fails_in_the_same_words_with_the_option_or_without():
    with_it, without = [await launched_after(dissolving(2.5, recheck=recheck)) for recheck in (True, False)]
    assert with_it == without and with_it is not None and "declares 0.0..2.0 for each firing" in with_it


@pytest.mark.asyncio
@pytest.mark.parametrize("few, words", [
    (1.5e308, "below the at_least 1.5e+308 set meanwhile"),
    (1.0, "declared 0.0..any as this firing began, and this firing gave 1e+308 along it: "),
])
async def test_the_limits_are_told_before_a_place_that_has_no_room(few, words):
    net = dissolving(1e308, most="any", capacity=None)
    NestedNets.add_amount(net, "Water", 1.7e308)
    await NetOperations.fire(net, "Dissolve")
    NetParams.set(net, "few", few)
    firing = await NetOperations.launch(net, "Dissolve")
    assert firing is not None and firing.outcome is not None and words in str(firing.outcome.error)
    assert ("has room for" in str(firing.outcome.error)) == (few == 1.0)


# --- what may be declared ---


def reasons(**declared: Any) -> str:
    with pytest.raises(ValueError) as refused:
        dissolving(**declared)
    said = str(refused.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]
    return said.replace("output arc 'dissolved' of transition 'Dissolve' on place 'Water': ", "")


NEITHER = (
    "it declares recheck_limits_when_landing, and neither of its limits is a net parameter, so none can change while a firing "
    "is under way: read one from a net parameter, at_most=Parameter(\"load\"), or leave the option out"
)
OF_AN_AMOUNT_LEFT = (
    "it declares recheck_limits_when_landing, which goes with an amount left to the transition function"
)


@pytest.mark.parametrize("least, most", [(None, 2), (0.5, 2), (0, "any")])
def test_it_is_refused_where_neither_limit_is_a_net_parameter(least, most):
    assert reasons(least=least, most=most, capacity=5 if most != "any" else None) == NEITHER


@pytest.mark.parametrize("least, most", [(None, LOAD), (FEW, 2), (FEW, "any"), (FEW, LOAD)])
def test_it_may_be_declared_where_one_limit_is_a_net_parameter(least, most):
    net = dissolving(least=least, most=most, capacity=5 if most != "any" else None)
    assert net.transitions[0].outputs[0].recheck_limits_when_landing is True


def test_it_is_told_after_the_arc_s_limits():
    assert reasons(least=3, most=2) == f"the at_least is 3.0, above the at_most 2.0; also, {NEITHER}"


def test_it_is_told_with_the_net_s_other_faults_in_the_order_declared():
    with pytest.raises(ValueError) as refused:
        NetOperations.build([
            QuantitativePlace("Water", "real"), QuantitativePlace("Air", "whole"),
            Transition("Dissolve", lambda: Results(), outputs=[
                Arcs.output("dissolved", "Water", at_most=2, recheck_limits_when_landing=True), Arcs.output("gas", "Air"),
            ]),
            Transition("Dissolve", lambda: None),
        ])
    said = str(refused.value)
    told = [said.index(words) for words in (NEITHER, "output arc 'gas' of transition 'Dissolve'", "Transition names must be unique")]
    assert told == sorted(told)


@pytest.mark.parametrize("declared, place, words", [
    ({"amount": 0.5}, QuantitativePlace("Water", "real"), OF_AN_AMOUNT_LEFT),
    ({"at_most": 2}, Place("Water", str), OF_AN_AMOUNT_LEFT),
    ({}, Place("Water", str), OF_AN_AMOUNT_LEFT),
])
def test_an_arc_that_leaves_no_amount_to_the_function_may_not_declare_it(declared, place, words):
    with pytest.raises(ValueError, match=re.escape(f"output arc 'dissolved' of transition 'Dissolve' on place 'Water': {words}")):
        NetOperations.build([place, Transition("Dissolve", lambda: Results(), outputs=[
            Arcs.output("dissolved", "Water", recheck_limits_when_landing=True, **declared),
        ])])


def test_an_arc_whose_amount_a_binding_function_gives_may_not_declare_it():
    with pytest.raises(ValueError, match=re.escape(OF_AN_AMOUNT_LEFT)):
        NetOperations.build([
            QuantitativePlace("Vat", "real", 5), QuantitativePlace("Water", "real"),
            Transition("Move", None, inputs=[Arcs.take("a", "Vat", amount="extent")], outputs=[
                Arcs.output("b", "Water", amount="extent", at_most=LOAD, recheck_limits_when_landing=True),
            ], binding_function=BindingFunctions.as_much_as_fits("extent")),
        ], params={"load": 2.0})


# --- drawn ---


@pytest.mark.parametrize("recheck, words", [(True, "rechecked when landing\\n<few>..<load>"), (False, "<few>..<load>")])
def test_it_is_written_at_the_place_above_the_limits(recheck, words):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import ArcMarks

    [edge] = RustworkxGraph.from_net(dissolving(recheck=recheck)).edges()
    assert ArcMarks.of_edge(edge) == {"headlabel": f'"{words}"'}


# --- on the wire ---


def test_the_topology_tells_it_and_leaves_it_out_where_it_is_not_declared():
    pytest.importorskip("petritype.runner")
    from petritype.runner import protocol as wire
    from petritype.runner.translate import Topologies

    for recheck in (True, False):
        topology = Topologies.of(dissolving(recheck=recheck)).wire()
        [arc] = topology["arcs"]
        assert arc.get("recheck_limits_when_landing", "left out") == (True if recheck else "left out")
        assert wire.Topology.model_validate(topology).wire() == topology


@pytest.mark.parametrize("fields, why", [
    ({"direction": "out", "at_least": 0.0, "at_most": 2.0}, "neither at_least nor at_most is a net parameter"),
    ({"direction": "out", "amount": 2.0}, "only an output arc that leaves its amount to the transition function carries it"),
    ({"direction": "out", "count": 1}, "only an output arc that leaves its amount to the transition function carries it"),
    ({"direction": "in", "does": "take", "list_of": "all", "at_least": 0, "at_most": {"parameter": "load"}},
     "only an output arc that leaves its amount to the transition function carries it"),
])
def test_a_reader_refuses_it_where_no_arc_declares_it(fields, why):
    pytest.importorskip("petritype.runner")
    from petritype.runner import protocol as wire

    with pytest.raises(ValueError, match=re.escape(f"arc 'x' has recheck_limits_when_landing; {why}")):
        wire.Arc.model_validate({"name": "x", "place": "Water", "transition": "T", "recheck_limits_when_landing": True, **fields})
