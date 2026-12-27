"""The ``at_least`` and ``at_most`` of an output arc that leaves its amount to the transition function
may each be a net parameter: read as it stands from the firing's first moment, for the room kept, and
as the firing lands, for what the function gave (rules/quantitative-places.md)."""

import re
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Net, NestedNets, NetJson, NetOperations, Parameter, PetritypeError, Place, QuantitativePlace, Results,
    Transition, TransitionStatuses,
)
from petritype.core.net_components import NetParams

LOAD, FEW = Parameter("load"), Parameter("few")


def dissolving(gives: Any = 0.5, params: Optional[dict] = None, kind: str = "real", least: Any = None, most: Any = LOAD,
               limits: Optional[dict] = None, water: Any = 0) -> Net:
    """``Dissolve`` waits for its launch and puts ``gives`` into ``Water``."""
    def dissolve() -> Results:
        return Results(dissolved=gives)

    return NetOperations.build([
        QuantitativePlace("Water", kind, water, **({"capacity": 3} if limits is None else limits)),
        Transition("Dissolve", dissolve, inline=True, waits_for_launch=True, outputs=[
            Arcs.output("dissolved", "Water", at_least=least, at_most=most),
        ]),
    ], params={"load": 2.0, "few": 0.0} if params is None else params, record_events=True)


def refusal(**declared: Any) -> str:
    with pytest.raises(ValueError) as refused:
        dissolving(**declared)
    said = str(refused.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]
    return said.replace("output arc 'dissolved' of transition 'Dissolve' on place 'Water': ", "")


def coming(net: Net) -> Any:
    return NestedNets.level(net, "Water").coming


# --- what may be declared ---


NEVER = "it would fit only while the place stands below its minimum"


@pytest.mark.parametrize("params, words", [
    ({"few": 0.0}, "the at_most is read from parameter 'load', which is no parameter of the net"),
    ({"load": 4.0, "few": 0.0},
     f"the at_most from parameter 'load' is 4.0, more than the capacity 3.0 less the minimum 0.0: {NEVER}"),
    ({"load": "any", "few": 0.0}, "the at_most from parameter 'load' is a str, not a real number"),
    ({"load": 0.0, "few": -1.0}, "the at_least from parameter 'few' is -1.0: an arc puts 0 or more; also, the at_most from "
     "parameter 'load' is 0.0: an arc's most is above 0"),
    ({"load": 1.0, "few": 1.5}, "the at_least from parameter 'few' is 1.5, above the at_most from parameter 'load', 1.0"),
])
def test_a_net_whose_parameters_give_no_such_limits_is_refused_telling_every_reason(params, words):
    assert refusal(params=params, least=FEW) == words


def test_an_output_arc_of_tokens_reads_no_limit_from_a_parameter():
    for name, declared in (("at_most", {"at_most": LOAD}), ("at_least", {"at_least": FEW, "at_most": 2})):
        with pytest.raises(ValueError, match=re.escape(
            f"output arc 'slip' of transition 'Bill' on place 'Slips': the {name} is the net parameter "
            f"{declared[name].name!r}, and the place holds tokens: an output arc of tokens declares a number of its own"
        )):
            NetOperations.build([
                Place("Slips", str), Transition("Bill", lambda: Results(), outputs=[Arcs.output("slip", "Slips", **declared)]),
            ], params={"load": 2, "few": 1})


# --- a set and a load ---


def test_a_set_that_would_break_the_limits_is_refused_and_changes_nothing():
    net = dissolving(least=FEW, params={"load": 2.0, "few": 1.0})
    said = "output arc 'dissolved' of transition 'Dissolve' on place 'Water': the"
    for name, value, why in (
        ("few", 2.5, "at_least from parameter 'few' is 2.5, above the at_most from parameter 'load', 2.0"),
        ("load", 0.5, "at_least from parameter 'few' is 1.0, above the at_most from parameter 'load', 0.5"),
        ("load", 3.5, f"at_most from parameter 'load' is 3.5, more than the capacity 3.0 less the minimum 0.0: {NEVER}"),
    ):
        with pytest.raises(PetritypeError, match=re.escape(f"setting parameter {name!r} is refused: {said} {why}")) as refused:
            NetParams.set(net, name, value)
        assert isinstance(refused.value, ValueError) and dict(net.params) == {"load": 2.0, "few": 1.0}
    NetParams.set(net, "load", 3.0)
    NetParams.set(net, "few", 2.5)


def test_a_load_is_judged_by_all_its_parameters_together():
    net, other = (dissolving(least=FEW, params=params) for params in ({"load": 1.0, "few": 0.5}, {"load": 3.0, "few": 2.0}))
    NetJson.load_into(net, NetJson.save(other))
    assert dict(net.params) == {"load": 3.0, "few": 2.0}


# --- the room kept, and the judging ---


@pytest.mark.asyncio
async def test_room_is_kept_for_the_most_as_it_stands_at_the_first_moment():
    net = dissolving()
    await NetOperations.fire(net, "Dissolve")
    assert coming(net) == 2.0 and type(coming(net)) is float
    NetParams.set(net, "load", 1.0)
    assert coming(net) == 2.0, "what a firing holds is held until it ends"
    await NetOperations.launch(net, "Dissolve")
    await NetOperations.fire(net, "Dissolve")
    assert coming(net) == 1.0


@pytest.mark.asyncio
async def test_a_whole_number_in_a_parameter_serves_for_a_real():
    net = dissolving(3.0, least=FEW, params={"load": 2, "few": 1})
    await NetOperations.fire(net, "Dissolve")
    [told] = net.drain_events()[-1].amounts
    assert type(coming(net)) is float and type(told.amount) is float and coming(net) == told.amount == 2.0
    firing = await NetOperations.launch(net, "Dissolve")
    assert firing is not None and firing.outcome is not None and "declares 1.0..2.0 for" in str(firing.outcome.error)


def test_whether_it_fits_follows_the_parameter():
    net = dissolving(water=1.5)
    assert not TransitionStatuses.of(net, "Dissolve").enabling.enabled
    NetParams.set(net, "load", 1.5)
    assert TransitionStatuses.of(net, "Dissolve").enabling.enabled


@pytest.mark.asyncio
@pytest.mark.parametrize("name, then, gives, why", [
    ("load", 1.0, 1.5, "declares 0.0..1.0 for each firing, and this firing gave 1.5 along it: to let it put more"),
    ("few", 1.0, 0.5, "declares 1.0..2.0 for each firing, and this firing gave 0.5 along it: to let it put less"),
    ("load", 1.0, 1.0, None), ("few", 1.0, 1.0, None),
])
async def test_what_the_function_gave_is_judged_by_the_limits_as_it_lands(name, then, gives, why):
    net = dissolving(gives, least=FEW)
    await NetOperations.fire(net, "Dissolve")
    NetParams.set(net, name, then)
    firing = await NetOperations.launch(net, "Dissolve")
    assert firing is not None and firing.outcome is not None
    if why is None:
        assert firing.outcome.landed and NestedNets.level(net, "Water").amount == gives
        return
    assert not firing.outcome.landed and why in str(firing.outcome.error)
    assert NestedNets.level(net, "Water").amount == 0.0 and coming(net) == 0.0


@pytest.mark.asyncio
async def test_a_most_set_higher_meanwhile_gives_a_firing_under_way_no_more_room_than_it_kept():
    net = dissolving(2.5)
    await NetOperations.fire(net, "Dissolve")
    NetParams.set(net, "load", 3.0)
    firing = await NetOperations.launch(net, "Dissolve")
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed
    assert "and this firing gave 2.5 along it: it keeps room for 2.0, the at_most as its first moment had it" in str(
        firing.outcome.error
    )


# --- drawn ---


@pytest.mark.parametrize("least, most, words", [(None, LOAD, "0.0..<load>"), (FEW, 2, "<few>..2.0"), (FEW, LOAD, "<few>..<load>")])
def test_a_parameter_is_written_at_the_place_in_angle_brackets(least, most, words):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import ArcMarks

    [edge] = RustworkxGraph.from_net(dissolving(least=least, most=most)).edges()
    assert ArcMarks.of_edge(edge) == {"headlabel": f'"{words}"'}
