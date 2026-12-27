"""The standard binding functions and amounts: "as much as fits" gives a named amount, the largest that
fits at every arc that names it, within the arcs' limits, and "cut to limits" cuts a designer's amount
down to the smallest most of the arcs that share it (rules/enabling.md 22 and 23)."""

from typing import Any, Optional

import pytest

from petritype import (
    AmountArc, Arcs, BindingFunctions, Candidates, HeldBack, Net, NestedNets, NetOperations, Parameter, Place, QuantitativePlace, Transition,
    TransitionStatuses,
)
from petritype.core.net_components import NetParams

pytestmark = pytest.mark.asyncio

FITS = BindingFunctions.as_much_as_fits("x")


def moving(take: Optional[dict] = None, put: Optional[dict] = None, *, vat: Any = 10, limits: Optional[dict] = None,
           tank: Optional[dict] = None, kind: str = "whole", others: Any = (), body: Any = None, function: Any = FITS,
           params: Optional[dict] = None, nodes: Any = (), outputs: Any = (), **declared: Any) -> Net:
    """``Move`` moves ``x`` from ``Vat`` into ``Tank``, as much as fits."""
    return NetOperations.build([
        QuantitativePlace("Vat", kind, vat, **(limits or {})), QuantitativePlace("Tank", kind, **(tank or {})),
        Transition("Move", body, binding_function=function, **declared, inputs=[
            Arcs.take("vat", "Vat", amount="x", **(take or {})), *others,
        ], outputs=[Arcs.output("tank", "Tank", amount="x", **(put or {})), *outputs]), *nodes,
    ], params=params, record_events=True, exposed=True)


def amounts(net: Net) -> tuple:
    return NestedNets.level(net, "Vat").amount, NestedNets.level(net, "Tank").amount


def standing(net: Net, name: str = "Move") -> tuple:
    status = TransitionStatuses.of(net, name)
    return status.enabling.enabled, status.enabling.enabling_degree, status.held_back


# --- as much as fits ---


@pytest.mark.parametrize("take, put, places, left", [
    ({}, {}, {}, (0, 10)),
    ({}, {}, {"limits": {"minimum": 4}}, (4, 6)),
    ({}, {}, {"tank": {"capacity": 7}}, (3, 7)),
    ({"at_most": 5}, {}, {"tank": {"capacity": 7}}, (5, 5)),
    ({"at_most": 5}, {"at_most": 3}, {}, (7, 3)),
    ({"at_least": 2}, {"at_least": 3, "at_most": 3}, {}, (7, 3)),
    ({}, {}, {"others": [Arcs.read("gauge", "Vat", amount=8)]}, (8, 2)),
])
async def test_it_moves_the_most_that_fits_at_every_arc_within_their_limits(take, put, places, left):
    net = moving(take, put, **places)
    await NetOperations.fire(net, wait=True)
    assert amounts(net) == left


async def test_nothing_can_move_where_that_is_below_the_largest_least_and_what_holds_it_back_is_told():
    net = moving({"at_least": 2}, {"at_least": 4}, vat=3)
    assert standing(net) == (False, 0, HeldBack(limit="minimum", arc="vat", place="Vat", asked=4, had=3))
    net = moving({"at_least": 4}, tank={"capacity": 3})
    assert standing(net) == (False, 0, HeldBack(limit="room", arc="tank", place="Tank", asked=4, had=3))
    assert standing(moving(vat=0)) == (False, 0, None), "0 would move nothing"


async def test_beside_a_token_an_amount_of_0_fits_with_no_least():
    def body(slip: str) -> None:
        return None

    def build(**take: Any) -> Net:
        return moving(take, vat=0, others=[Arcs.take("slip", "Slips")], body=body, nodes=[Place("Slips", str, ["a"])])

    assert standing(build())[:2] == (True, 1) and standing(build(at_least=1))[:2] == (False, 0)


async def test_a_limit_that_is_a_parameter_bounds_it_as_it_stands():
    net = moving({"at_least": 3, "at_most": Parameter("limit")}, params={"limit": 4}, auto_concurrency=5)
    assert standing(net) == (True, 2, None)
    NetParams.set(net, "limit", 10)
    assert standing(net) == (True, 1, None)
    await NetOperations.fire(net, wait=True)
    assert amounts(net) == (0, 10)


async def test_it_fills_and_empties_to_the_limit_itself():
    net = NetOperations.build([
        QuantitativePlace("Dissolved", "real", 0.3, capacity=0.9), QuantitativePlace("Vat", "real", 0.7, minimum=0.1),
        Transition("Fill", None, binding_function=FITS, outputs=[Arcs.output("gas", "Dissolved", amount="x")]),
        Transition("Empty", None, binding_function=FITS, waits_for_launch=True, inputs=[Arcs.take("wine", "Vat", amount="x")]),
    ], record_events=True)
    await NetOperations.fire(net, "Fill")
    assert NestedNets.level(net, "Dissolved").amount == 0.9
    assert net.drain_events()[0].amounts[0].amount == 0.6000000000000001
    await NetOperations.fire(net, "Empty")
    assert NestedNets.level(net, "Vat").amount == 0.09999999999999998
    await NetOperations.launch(net, "Empty")
    assert NestedNets.level(net, "Vat").amount == 0.1


async def test_beside_a_fixed_take_there_it_gives_the_room_that_take_leaves():
    net = NetOperations.build([QuantitativePlace("Mix", "real", 0.3, capacity=0.5), Transition(
        "Stir", None, binding_function=FITS, inputs=[Arcs.take("out", "Mix", amount=0.1)], outputs=[Arcs.output("back", "Mix", amount="x")],
    )])
    await NetOperations.fire(net, "Stir")
    assert NestedNets.level(net, "Mix").amount == 0.5


async def test_what_is_put_back_where_it_is_taken_sets_no_bound():
    net = NetOperations.build([QuantitativePlace("Mix", "whole", 5, capacity=5), Transition(
        "Stir", None, binding_function=FITS, inputs=[Arcs.take("out", "Mix", amount="x")], outputs=[Arcs.output("back", "Mix", amount="x")],
    )], record_events=True)
    await NetOperations.fire(net, "Stir")
    assert net.drain_events()[0].amounts[0].amount == 5 and NestedNets.level(net, "Mix").amount == 5


async def test_with_a_tolerance_the_least_is_judged_with_that_of_the_place_that_bounds_the_amount():
    near = {"absolute_tolerance": 0.1}
    net = moving({"at_least": 1}, vat=0.95, kind="real", limits=near)
    await NetOperations.fire(net, wait=True)
    assert amounts(net) == (0.0, 0.95), "the answer is the figure itself"
    assert standing(moving({"at_least": 1}, vat=0.85, kind="real", limits=near))[:2] == (False, 0)
    net = moving({"at_least": 1}, vat=5, kind="real", limits=near, tank={"capacity": 0.95})
    assert standing(net)[:2] == (False, 0), "Tank bounds it, and declares no tolerance"
    net = moving({}, {"at_least": 1}, vat=5, kind="real", tank={"amount": 0.5, "capacity": 1.45, **near})
    assert standing(net)[:2] == (True, 1)
    net = moving({"at_least": 1}, vat=0.95, kind="real", limits=near, tank={"capacity": 0.95})
    assert standing(net)[:2] == (True, 1), "of two that bound it alike the first"
    net = moving({}, {"at_least": 1}, vat=0.95, kind="real", limits=near)
    assert standing(net)[:2] == (False, 0), "the arc into Tank is judged by Tank's, which has none"


def refusal(function: Any, *inputs: Any, outputs: Any = (), params: Optional[dict] = None) -> str:
    with pytest.raises(ValueError) as refused:
        NetOperations.build([
            QuantitativePlace("Vat", "whole", 9), QuantitativePlace("Tank", "whole"),
            Transition("Move", None, binding_function=function, inputs=inputs, outputs=outputs),
        ], params=params)
    return str(refused.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]


async def test_beside_another_named_amount_it_is_refused():
    assert refusal(FITS, Arcs.take("vat", "Vat", amount="x"), outputs=[Arcs.output("tank", "Tank", amount="y")]) == (
        "transition 'Move' names the amount 'y', along output arc 'tank', and its binding function 'as_much_as_fits' gives the "
        "amount 'x' alone"
    )


async def test_where_nothing_bounds_the_amount_it_is_refused():
    said = (
        "the binding function 'as_much_as_fits' of transition 'Move' gives the amount 'x', and nothing bounds it, so there is no "
        "largest that fits: no arc that moves it takes it, declares an at_most, or puts it into a place with a capacity"
    )
    assert refusal(FITS, outputs=[Arcs.output("tank", "Tank", amount="x", at_least=2)]) == said
    for most in (3, Parameter("load")):
        net = NetOperations.build([QuantitativePlace("Tank", "whole"), Transition(
            "Move", None, binding_function=FITS, outputs=[Arcs.output("tank", "Tank", amount="x", at_most=most)],
        )], params={"load": 3})
        await NetOperations.fire(net, "Move")
        assert NestedNets.level(net, "Tank").amount == 3


# --- cut to limits ---


def cutting(gives: Any, asked: Optional[list] = None, kind: Any = AmountArc) -> Any:
    def wish(vat: Any) -> Any:
        if asked is not None:
            asked.append(vat)
        return gives

    wish.__annotations__ = {"vat": kind}
    return BindingFunctions.cut_to_limits(wish)


@pytest.mark.counts_calls
async def test_cut_to_limits_cuts_an_amount_down_to_the_smallest_most_of_the_arcs_that_share_it():
    for take, put, moved in ((5, 3, 3), (3, 5, 3), (None, 4, 4), (9, None, 8), (None, None, 8)):
        asked: list = []
        net = moving({"at_most": take}, {"at_most": put}, function=cutting({"x": 8}, asked))
        await NetOperations.fire(net, wait=True)
        assert amounts(net) == (10 - moved, moved) and len(asked) == 1
        assert asked[0].at_most == take, "the function is handed the limits all the same"


async def test_cut_to_limits_still_moves_nothing_below_a_least_and_judges_what_is_left_by_the_places():
    assert standing(moving({"at_least": 3, "at_most": 5}, function=cutting({"x": 2}))) == (False, 0, None)
    assert standing(moving({"at_most": 5}, function=cutting(None))) == (False, 0, None)
    net = moving({"at_most": 5}, vat=4, function=cutting({"x": 8}))
    assert standing(net) == (False, 0, HeldBack(limit="minimum", arc="vat", place="Vat", asked=5, had=4))


async def test_cut_to_limits_judges_the_answer_before_it_cuts_it():
    net = moving({"at_most": 5}, function=cutting({"x": 8.5}))
    with pytest.raises(ValueError, match="the binding function 'wish' of transition 'Move': the amount 'x' it answered is 8.5, a float"):
        await NetOperations.fire(net, "Move")


async def test_cut_to_limits_cuts_tokens_and_amounts_of_one_answer():
    def everything(cases: Candidates[int], fuel: AmountArc) -> dict:
        return {"cases": list(cases), "litres": 7}

    def load(cases: list[int]) -> None:
        return None

    net = NetOperations.build([
        Place("Shelf", int, [1, 2, 3]), QuantitativePlace("Fuel", "whole", 9),
        Transition("Load", load, inline=True, binding_function=BindingFunctions.cut_to_limits(everything), inputs=[
            Arcs.take("cases", "Shelf", list_of="all", at_most=2), Arcs.take("fuel", "Fuel", amount="litres", at_most=4),
        ]),
    ])
    await NetOperations.fire(net, "Load")
    assert list(net.place("Shelf").tokens) == [3] and NestedNets.level(net, "Fuel").amount == 5


# --- drawn ---


async def test_the_box_shows_who_gives_the_amount():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    for function, words in ((FITS, "binding x as much as fits"), (cutting({"x": 1}), "binding wish cut to limits")):
        net = moving({"at_most": 5}, function=function)
        source = RustworkxToGraphviz.dot_source(
            RustworkxGraph.from_net(net), *RustworkxToGraphviz.activation_coloured_attr_functions(net),
        )
        assert words in source and "x 0..5" in source and "chosen" not in source.replace("marked chosen", "")
