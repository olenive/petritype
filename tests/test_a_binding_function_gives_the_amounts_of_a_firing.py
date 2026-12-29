"""A transition's binding function gives every amount its arcs name, with the tokens of the arcs it
decides, in one answer: what it is handed, how its answer is judged against each arc's limits and each
place's, and what a firing then holds (rules/enabling.md 16 to 21, rules/quantitative-places.md)."""

import datetime
import math
from typing import Any, Optional

import pytest

from petritype import (
    AmountArc, AmountBeingReadError, Arcs, BindingFunctions, Candidates, ExecutionMode, Guards, HeldBack, Landed, Launched, Level, Net,
    NestedNets, NetOperations, NotEnabledError, Parameter, Place, Priorities, QuantitativePlace, Results, RunContext, Runner, Timings, Transition,
    TransitionStatuses,
)
from petritype.core.events import FiringAmount
from petritype.core.net_components import KeptAnswerError, NetParams

pytestmark = pytest.mark.asyncio


def giving(gives: Any, asked: Optional[list] = None) -> Any:
    """A binding function that answers ``gives``, or what it returns, whatever stands anywhere."""
    def ask(vat: AmountArc) -> Any:
        if asked is not None:
            asked.append(vat)
        return gives() if callable(gives) else gives

    return BindingFunctions.function(ask)


def drawing(function: Any, vat: Any = 10, take: Optional[dict] = None, put: Optional[dict] = None, *, limits: Optional[dict] = None,
            tank: Optional[dict] = None, others: Any = (), params: Any = None, body: Any = None, kind: str = "whole",
            nodes: Any = (), **declared: Any) -> Net:
    """``Draw`` moves the amount ``x`` from ``Vat`` into ``Tank``."""
    if kind == "real" and not isinstance(function, dict):
        function.call.__annotations__ = {"vat": AmountArc[float]}
    return NetOperations.build([
        QuantitativePlace("Vat", kind, vat, **(limits or {})), QuantitativePlace("Tank", kind, **(tank or {})),
        Transition("Draw", body, binding_function=function, **declared,
                   inputs=[Arcs.take("vat", "Vat", amount="x", **(take or {})), *others],
                   outputs=[Arcs.output("tank", "Tank", amount="x", **(put or {}))]), *nodes,
    ], params=params, record_events=True, exposed=True)


def enabling(net: Net, name: str = "Draw") -> tuple[bool, int]:
    found = TransitionStatuses.of(net, name).enabling
    return found.enabled, found.enabling_degree


def held_back(net: Net, name: str = "Draw") -> Any:
    return TransitionStatuses.of(net, name).held_back


def amount(net: Net, place: str) -> Any:
    return NestedNets.level(net, place).amount


def figures(net: Net, place: str) -> tuple:
    level = NestedNets.level(net, place)
    return level.amount, level.out, level.coming


# --- the reaction ---


def share_by_room(acid: AmountArc[float], water: AmountArc[float]) -> Optional[dict[str, float]]:
    """Up to 1.0 of acid reacts; its gas dissolves in proportion to the room left in the water."""
    assert water.level.room is not None and water.level.capacity is not None
    extent = min(acid.level.available, 1.0 if acid.at_most is None else acid.at_most)
    if extent <= 0:
        return None
    into_water = min(extent * water.level.room / water.level.capacity, water.level.room)
    return {"extent": extent, "into_water": into_water, "into_air": extent - into_water}


def reaction() -> Net:
    return NetOperations.build([
        QuantitativePlace("Acid", "real", 3.0), QuantitativePlace("Dissolved", "real", capacity=2.0),
        QuantitativePlace("Escaped", "real"),
        Transition("React", None, binding_function=BindingFunctions.function(share_by_room),
                   inputs=[Arcs.take("acid", "Acid", amount="extent", at_most=1.0)],
                   outputs=[Arcs.output("water", "Dissolved", amount="into_water"), Arcs.output("air", "Escaped", amount="into_air")]),
    ], record_events=True)


async def test_the_reaction_leaves_1_75_dissolved_and_1_25_escaped_and_is_then_at_rest():
    net, seen = reaction(), []
    while await NetOperations.fire(net, wait=True):
        seen.append((amount(net, "Acid"), amount(net, "Dissolved"), amount(net, "Escaped")))
    assert seen == [(2.0, 1.0, 0.0), (1.0, 1.5, 0.5), (0.0, 1.75, 1.25)]
    assert enabling(net, "React") == (False, 0) and held_back(net, "React") is None


async def test_an_observer_is_told_of_a_named_amount_what_it_is_told_of_a_fixed_one():
    net = reaction()
    await NetOperations.fire(net, wait=True)
    launched, landed = net.drain_events()
    assert isinstance(launched, Launched) and isinstance(landed, Landed)
    real = Level[float]
    assert launched.amounts == (
        FiringAmount("acid", "Acid", "take", 1.0, real(amount=2.0, out=1.0)),
        FiringAmount("water", "Dissolved", "put", 1.0, real(amount=0.0, coming=1.0, capacity=2.0)),
        FiringAmount("air", "Escaped", "put", 0.0, real(amount=0.0)),
    )
    assert landed.amounts == (
        FiringAmount("acid", "Acid", "take", 1.0, real(amount=2.0)),
        FiringAmount("water", "Dissolved", "put", 1.0, real(amount=1.0, capacity=2.0)),
        FiringAmount("air", "Escaped", "put", 0.0, real(amount=0.0)),
    )


# --- what it is handed ---


async def test_it_is_handed_each_arc_it_names_with_its_number_its_level_and_its_limits():
    seen: dict[str, Any] = {}

    def look(vat: AmountArc, tank: AmountArc, fed: AmountArc, gauge: AmountArc, left: AmountArc, spilt: AmountArc, few: int) -> dict:
        seen.update(vat=vat, tank=tank, fed=fed, gauge=gauge, left=left, spilt=spilt, few=few)
        return {"x": 4}

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 10, minimum=1), QuantitativePlace("Tank", "whole", 2, capacity=9),
        QuantitativePlace("Feed", "whole", 6), QuantitativePlace("Drip", "whole", -3, minimum=-9, capacity=20),
        Transition("Draw", lambda: Results(spilt=1), binding_function=BindingFunctions.function(look), inline=True, inputs=[
            Arcs.take("vat", "Vat", amount="x", at_least=Parameter("few"), at_most=Parameter("load")),
            Arcs.read("gauge", "Vat", amount=2), Arcs.take("fed", "Feed", amount=5), Arcs.read("left", "Drip", amount="all", at_least=-5),
        ], outputs=[Arcs.output("tank", "Tank", amount="x", at_most=7), Arcs.output("spilt", "Drip", at_most=3)]),
    ], params={"few": 3, "load": 6})
    assert enabling(net) == (True, 1)
    vat = Level(amount=10, minimum=1, reading=2)
    assert seen["vat"] == AmountArc(level=vat, at_least=3, at_most=6) and seen["vat"].arc_amount is None
    assert seen["tank"] == AmountArc(level=Level(amount=2, capacity=9), at_most=7)
    assert seen["fed"] == AmountArc(arc_amount=5, level=Level(amount=1)), "what is fixed has gone, and declares no limits"
    assert seen["gauge"] == AmountArc(arc_amount=2, level=vat)
    drip = Level(amount=-3, minimum=-9, capacity=20, coming=3)
    assert seen["left"] == AmountArc(arc_amount=-3, level=drip, at_least=-5)
    assert seen["spilt"] == AmountArc(level=drip, at_most=3), "one left to the transition function is not settled either"
    assert seen["few"] == 3 and all(type(each) is AmountArc for name, each in seen.items() if name != "few")
    NetParams.set(net, "load", 5)
    assert enabling(net) == (True, 1) and seen["vat"].at_most == 5, "a parameter is handed as its current value"


async def test_at_a_place_of_reals_every_number_it_is_handed_is_a_real():
    asked: list = []
    net = drawing(giving({"x": 1}, asked), 3, {"at_most": 2}, kind="real")
    assert enabling(net) == (True, 1)
    assert asked == [AmountArc[float](level=Level[float](amount=3.0), at_least=0.0, at_most=2.0)]
    assert [type(each) for each in (asked[0].at_least, asked[0].at_most, asked[0].level.amount)] == [float] * 3
    await NetOperations.fire(net, wait=True)
    assert type(amount(net, "Tank")) is float


async def test_one_made_by_hand_has_no_limits_unless_given_and_they_are_of_its_kind():
    made = AmountArc[float](level=Level[float](amount=3.0))
    assert (made.arc_amount, made.at_most) == (None, None) and repr(made.at_least) == "0.0"
    assert share_by_room(
        AmountArc[float](level=Level[float](amount=3.0), at_most=0.5), AmountArc[float](level=Level[float](amount=1.0, capacity=2.0)),
    ) == {"extent": 0.5, "into_water": 0.25, "into_air": 0.25}
    with pytest.raises(ValueError, match="the arc's at_least is 1, an int, not a real, which is a float; also, .* at_most is 2, an int"):
        AmountArc[float](level=Level[float](amount=3.0), at_least=1, at_most=2)


async def test_one_function_serves_arcs_with_different_limits():
    def fill(vat: AmountArc) -> dict:
        assert vat.at_most is not None
        return {"x": min(vat.level.available, vat.at_most)}

    fills = BindingFunctions.function(fill)
    net = NetOperations.build([QuantitativePlace("Vat", "whole", 10), QuantitativePlace("Tank", "whole"), *(
        Transition(name, None, binding_function=fills, inputs=[Arcs.take("vat", "Vat", amount="x", at_most=most)],
                   outputs=[Arcs.output("tank", "Tank", amount="x")]) for name, most in (("Small", 2), ("Big", 5))
    )])
    for name, left in (("Small", 8), ("Big", 3)):
        await NetOperations.fire(net, name)
        assert amount(net, "Vat") == left


# --- the arcs' own limits ---


async def test_an_answer_below_at_least_means_that_nothing_can_move():
    for declared in ({"take": {"at_least": 3}}, {"put": {"at_least": 3}}):
        net = drawing(giving({"x": 2}), **declared)
        assert enabling(net) == (False, 0) and held_back(net) is None
        assert enabling(drawing(giving({"x": 3}), **declared)) == (True, 1)


async def test_an_answer_above_at_most_holds_the_transition_back_and_the_state_says_which_limit_holds_it():
    net = drawing(giving({"x": 6}), take={"at_most": 5})
    assert enabling(net) == (False, 0)
    assert held_back(net) == HeldBack(limit="at_most", arc="vat", place="Vat", asked=6, had=5)
    with pytest.raises(NotEnabledError, match="input arc 'vat' takes at most 5: the firing would take 6"):
        await NetOperations.fire(net, "Draw")
    net = drawing(giving({"x": 6}), take={"at_most": 8}, put={"at_most": 5})
    assert held_back(net) == HeldBack(limit="at_most", arc="tank", place="Tank", asked=6, had=5)
    with pytest.raises(NotEnabledError, match="output arc 'tank' puts at most 5: the firing would put 6"):
        await NetOperations.fire(net, "Draw")


async def test_an_arc_s_limit_is_told_before_a_place_s():
    net = drawing(giving({"x": 12}), take={"at_most": 5}, tank={"capacity": 7})
    assert held_back(net).limit == "at_most"
    net = drawing(giving({"x": 12}), put={"at_most": 5}, tank={"capacity": 7})
    assert held_back(net).limit == "at_most" and held_back(net).arc == "tank"


async def test_an_arc_s_limit_is_told_before_that_of_a_place_of_tokens():
    def body(slip: int) -> int:
        return slip

    def build(gives: int, take: Optional[int], put: Optional[int]) -> Net:
        return NetOperations.build([
            QuantitativePlace("Vat", "whole", 10), QuantitativePlace("Tank", "whole"), Place("Slips", int, [1]),
            Place("Out", int, [0], capacity=1),
            Transition("Draw", body, binding_function=giving({"x": gives}), inputs=[
                Arcs.take("slip", "Slips"), Arcs.take("vat", "Vat", amount="x", at_most=take),
            ], outputs=[Arcs.output("out", "Out"), Arcs.output("tank", "Tank", amount="x", at_most=put)]),
        ])

    for take, put, arc in ((5, None, "vat"), (None, 5, "tank")):
        assert held_back(build(6, take, put)).arc == arc
        assert held_back(build(5, take, put)) == HeldBack(limit="room", arc="out", place="Out", asked=1, had=0)


async def test_the_limits_are_read_from_a_parameter_as_it_stands():
    net = drawing(giving({"x": 4}), take={"at_least": Parameter("few"), "at_most": Parameter("load")}, params={"few": 0, "load": 3})
    assert held_back(net) == HeldBack(limit="at_most", arc="vat", place="Vat", asked=4, had=3)
    NetParams.set(net, "load", 6)
    assert enabling(net) == (True, 1)
    NetParams.set(net, "few", 5)
    assert enabling(net) == (False, 0) and held_back(net) is None


async def test_the_answer_is_never_changed():
    net = drawing(giving({"x": 3}), take={"at_least": 1, "at_most": 5})
    await NetOperations.fire(net, wait=True)
    assert (amount(net, "Vat"), amount(net, "Tank")) == (7, 3)


# --- the places' limits ---


@pytest.mark.parametrize("declared, told", [
    ({"vat": 5, "limits": {"minimum": 2}}, HeldBack(limit="minimum", arc="vat", place="Vat", asked=4, had=3)),
    ({"tank": {"capacity": 3}}, HeldBack(limit="room", arc="tank", place="Tank", asked=4, had=3)),
    ({"vat": 3, "tank": {"capacity": 3}}, HeldBack(limit="minimum", arc="vat", place="Vat", asked=4, had=3)),
])
async def test_what_does_not_fit_a_place_holds_it_back_and_the_figures_are_told(declared, told):
    net = drawing(giving({"x": 4}), **declared)
    assert enabling(net) == (False, 0) and held_back(net) == told


async def test_an_order_too_large_waits_while_a_small_one_sells():
    def order_s(order: int, stock: AmountArc) -> dict:
        return {"quantity": order}

    net = NetOperations.build([
        Place("Orders", int, [8, 3]), QuantitativePlace("Stock", "whole", 5),
        Transition("Sell", lambda order: None, inline=True, binding_function=BindingFunctions.function(order_s),
                   inputs=[Arcs.take("order", "Orders"), Arcs.take("stock", "Stock", amount="quantity")]),
    ])
    await NetOperations.fire(net, wait=True)
    assert list(net.place("Orders").tokens) == [8] and amount(net, "Stock") == 2
    assert held_back(net, "Sell") == HeldBack(limit="minimum", arc="stock", place="Stock", asked=8, had=2)


async def test_a_named_take_that_other_firings_reads_forbid_is_held_back_where_a_fixed_one_waits():
    def three(vat: AmountArc) -> dict:
        return {"x": 3}

    net = NetOperations.build([
        QuantitativePlace("Wine", "whole", 10, minimum=1),
        Transition("Taste", None, auto_concurrency=3, waits_for_launch=True, inputs=[
            Arcs.take("sip", "Wine", amount=2), Arcs.read("body", "Wine", amount=5), Arcs.read("rest", "Wine", amount="all", at_least=1),
        ]),
        Transition("Pour", None, inputs=[Arcs.take("out", "Wine", amount=3)]),
        Transition("Draw", None, binding_function=BindingFunctions.function(three), inputs=[Arcs.take("vat", "Wine", amount="x")]),
    ])
    for _ in range(2):
        await NetOperations.fire(net, "Taste")
    assert enabling(net, "Pour") == (True, 0) and enabling(net) == (False, 0)
    assert held_back(net) == HeldBack(limit="read", arc="vat", place="Wine", asked=3, had=1)
    with pytest.raises(AmountBeingReadError):
        await NetOperations.fire(net, "Pour")
    with pytest.raises(NotEnabledError, match="firings read 5 of the 6 that place 'Wine' holds, so 1 may be taken and not the 3 of"):
        await NetOperations.fire(net, "Draw")


async def test_its_own_read_is_held_beside_a_named_take():
    seen: list = []

    def all_of_it(vat: AmountArc) -> dict:
        seen.append(vat.level.available)
        return {"x": vat.level.available}

    def more(vat: AmountArc) -> dict:
        return {"x": vat.level.available + 1}

    def sip(function: Any) -> Net:
        return NetOperations.build([QuantitativePlace("Wine", "whole", 10, minimum=1), Transition(
            "Draw", None, binding_function=BindingFunctions.function(function),
            inputs=[Arcs.take("vat", "Wine", amount="x"), Arcs.read("body", "Wine", amount=5)],
        )])

    assert enabling(sip(all_of_it)) == (True, 1) and seen == [5]
    assert enabling(sip(more)) == (False, 0) and held_back(sip(more)) is None, "its own read leaves no binding"


async def test_a_named_put_beside_a_fixed_take_is_compared_with_the_room_it_was_handed():
    seen: list = []

    def fill(mix: AmountArc[float], take: AmountArc[float]) -> dict:
        seen.append(take.level)
        return {"x": mix.level.room if mix.arc_amount is None else 0.0}

    net = NetOperations.build([QuantitativePlace("Mix", "real", 0.3, capacity=0.5), Transition(
        "Stir", None, binding_function=BindingFunctions.function(fill),
        inputs=[Arcs.take("take", "Mix", amount=0.1)], outputs=[Arcs.output("mix", "Mix", amount="x")],
    )])
    await NetOperations.fire(net, "Stir")
    assert (seen[0].amount, seen[0].room) == (0.19999999999999998, 0.30000000000000004)
    assert amount(net, "Mix") == 0.5


@pytest.mark.counts_calls
async def test_of_a_named_put_beside_a_named_take_the_put_less_the_take_is_compared_with_the_room():
    seen: list = []

    def swirl(by: float, out: AmountArc[float]) -> dict:
        seen.append((out.level.available, out.level.room))
        return {"t": 0.1, "x": 0.1 + by}

    net = NetOperations.build([QuantitativePlace("Mix", "real", 0.3, capacity=0.5), Transition(
        "Swirl", None, binding_function=BindingFunctions.function(swirl),
        inputs=[Arcs.take("out", "Mix", amount="t")], outputs=[Arcs.output("back", "Mix", amount="x")],
    )], params={"by": 0.2})
    assert held_back(net, "Swirl") is None, "0.20000000000000004 is the 0.2 there is room for"
    assert seen == [(0.3, 0.2)]
    NetParams.set(net, "by", 0.25)
    assert held_back(net, "Swirl") == HeldBack(limit="room", arc="back", place="Mix", asked=0.24999999999999997, had=0.2)
    NetParams.set(net, "by", 0.125)
    await NetOperations.fire(net, "Swirl")
    assert amount(net, "Mix") == pytest.approx(0.425)


async def test_a_fixed_put_beside_a_named_take_is_judged_with_the_answer():
    def out_of(mix: AmountArc, takes: int) -> dict:
        return {"x": takes}

    net = NetOperations.build([QuantitativePlace("Mix", "whole", 5, capacity=5), Transition(
        "Swap", None, binding_function=BindingFunctions.function(out_of),
        inputs=[Arcs.take("mix", "Mix", amount="x")], outputs=[Arcs.output("back", "Mix", amount=2)],
    )], params={"takes": 1})
    assert held_back(net, "Swap") == HeldBack(limit="room", arc="back", place="Mix", asked=1, had=0)
    NetParams.set(net, "takes", 3)
    await NetOperations.fire(net, "Swap")
    assert amount(net, "Mix") == 4


async def test_a_place_that_may_go_below_0_gives_down_to_its_minimum():
    def out_of(balance: AmountArc, sum: int) -> dict:
        return {"x": sum}

    net = NetOperations.build([QuantitativePlace("Balance", "whole", 100, minimum=-500), Transition(
        "Pay", None, binding_function=BindingFunctions.function(out_of), inputs=[Arcs.take("balance", "Balance", amount="x")],
    )], params={"sum": 601})
    assert held_back(net, "Pay") == HeldBack(limit="minimum", arc="balance", place="Balance", asked=601, had=600)
    NetParams.set(net, "sum", 600)
    await NetOperations.fire(net, "Pay")
    assert amount(net, "Balance") == -500


async def test_a_survey_and_an_inhibitor_beside_a_named_take():
    for amount_taken, enabled in ((7, True), (8, False)):
        net = drawing(giving({"x": amount_taken}), others=[Arcs.read("rest", "Vat", amount="all", at_least=3)])
        assert enabling(net) == (enabled, int(enabled)) and held_back(net) is None
    net = drawing(giving({"x": 7}), others=[Arcs.inhibit("full", "Vat", amount=10)])
    assert enabling(net) == (False, 0), "it counts what is there before the firing"


# --- what would move nothing ---


async def test_none_moves_nothing_and_neither_does_a_firing_whose_every_amount_is_0():
    for gives in (None, {"x": 0}):
        net = drawing(giving(gives))
        assert enabling(net) == (False, 0) and held_back(net) is None
    net = drawing(giving({"x": 0.05}), 5, kind="real", limits={"absolute_tolerance": 0.1}, tank={"absolute_tolerance": 0.1})
    assert enabling(net) == (False, 0), "each amount is nothing at its own place"


async def test_an_amount_of_0_fires_beside_a_token_or_an_output_that_may_still_carry_something():
    def body(slip: str) -> None:
        return None

    net = drawing(giving({"x": 0}), others=[Arcs.take("slip", "Slips")], body=body, nodes=[Place("Slips", str, ["a"])])
    assert enabling(net) == (True, 1)
    nothing = giving({"x": 0})
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 3), QuantitativePlace("Drip", "whole"), Place("Slips", str),
        *(Transition(name, lambda: Results(), binding_function=nothing, inputs=[Arcs.take("vat", "Vat", amount="x")],
                     outputs=[output])
          for name, output in (("Leave", Arcs.output("drip", "Drip", at_most=1)), ("Tell", Arcs.output("slip", "Slips", at_most=1)))),
    ])
    assert enabling(net, "Leave") == (True, 1) and enabling(net, "Tell") == (True, 1)
    net = drawing(giving({"x": 0}), others=[Arcs.read("gauge", "Vat", amount=1)])
    assert enabling(net) == (False, 0), "a read moves nothing"


# --- an answer that is none ---


GIVES = "The arcs it decides: none. The amounts it gives: 'x'"


@pytest.mark.parametrize("answer, error, words", [
    ({}, ValueError, "answered no amount 'x'; it answers each amount its transition's arcs name, 0 for nothing, or None where "
     "nothing can move"),
    ({"x": 1, "y": 2}, ValueError, "answered 'y', which is no arc it decides and no amount of its transition; it answers the tokens "
     f"of each arc it asks for as Candidates and the amounts its arcs name, and nothing else. {GIVES}"),
    ({"x": 1, "vat": 1}, ValueError, "answered 'vat', which is no arc it decides"),
    ({"x": -1}, ValueError, "Draw': the amount 'x' it answered is -1: an arc moves 0 or more"),
    ({"x": 1.0}, ValueError, "Draw': the amount 'x' it answered is 1.0, a float, not a whole number, which is an int"),
    ({"x": True}, ValueError, "Draw': the amount 'x' it answered is a bool, not a whole number"),
    ({"x": None}, ValueError, "Draw': the amount 'x' it answered is a NoneType, not a whole number"),
    (3, TypeError, f"answered int; it answers a dict, by name, of each amount it gives and of the tokens each arc it decides takes, or "
     f"None where nothing can move. {GIVES}"),
])
async def test_an_answer_that_leaves_out_an_amount_or_gives_what_is_none_is_an_error(answer, error, words):
    net = drawing(giving(answer))
    with pytest.raises(error) as met:
        await NetOperations.fire(net, "Draw")
    assert "the binding function 'ask' of transition 'Draw" in str(met.value) and words in str(met.value)
    assert TransitionStatuses.of(net, "Draw").binding_failed


@pytest.mark.parametrize("answer", [math.nan, math.inf, 2**53 + 1])
async def test_a_real_it_gives_is_finite_and_a_whole_number_serves_where_a_float_holds_it(answer):
    with pytest.raises(ValueError, match="the amount 'x' it answered is "):
        await NetOperations.fire(drawing(giving({"x": answer}), kind="real"), "Draw")
    net = drawing(giving({"x": 2}), kind="real")
    await NetOperations.fire(net, "Draw")
    assert repr(amount(net, "Tank")) == "2.0" and [repr(each.amount) for each in net.drain_events()[0].amounts] == ["2.0", "2.0"]


# --- tokens and amounts in one answer ---


async def test_one_function_decides_an_arc_of_all_and_gives_an_amount_in_the_same_answer():
    def load(parcels: Candidates[int], fuel: AmountArc) -> Optional[dict]:
        chosen = [parcel for parcel in parcels if parcel <= fuel.level.available][:2]
        return {"parcels": chosen, "litres": sum(chosen)} if chosen else None

    def drive(parcels: list[int], fuel: AmountArc) -> Results:
        return Results(sent=[sum(parcels), fuel.arc_amount])

    net = NetOperations.build([
        Place("Parcels", int, [9, 2, 3, 1]), QuantitativePlace("Fuel", "whole", 6), Place("Sent", list[int]),
        Transition("Drive", drive, inline=True, binding_function=BindingFunctions.function(load), inputs=[
            Arcs.take("parcels", "Parcels", list_of="all"), Arcs.take("fuel", "Fuel", amount="litres"),
        ], outputs=[Arcs.output("sent", "Sent")]),
    ])
    await NetOperations.fire(net, "Drive")
    assert list(net.place("Parcels").tokens) == [9, 1] and amount(net, "Fuel") == 1 and list(net.place("Sent").tokens) == [[5, 5]]
    await NetOperations.fire(net, "Drive")
    assert list(net.place("Parcels").tokens) == [9] and amount(net, "Fuel") == 0
    assert enabling(net, "Drive") == (False, 0), "one that says nothing can move moves neither"


async def test_where_a_guard_refuses_the_search_goes_on_to_the_next_choice():
    def order_s(order: int) -> dict:
        return {"quantity": order}

    def small(quantity: int, stock: AmountArc) -> bool:
        assert stock.arc_amount == quantity and stock.level.amount == 20 - quantity
        return quantity < 5

    net = NetOperations.build([
        Place("Orders", int, [8, 3]), QuantitativePlace("Stock", "whole", 20),
        Transition("Sell", lambda order: None, inline=True, binding_function=BindingFunctions.function(order_s),
                   guard=Guards.function(small),
                   inputs=[Arcs.take("order", "Orders"), Arcs.take("stock", "Stock", amount="quantity")]),
    ])
    await NetOperations.fire(net, "Sell")
    assert list(net.place("Orders").tokens) == [8] and amount(net, "Stock") == 17


async def test_a_guard_of_a_fixed_amount_alone_is_asked_before_the_function():
    asked: list = []

    def never(fed: AmountArc) -> bool:
        return False

    net = drawing(giving({"x": 1}, asked), others=[Arcs.take("fed", "Feed", amount=1)], guard=Guards.function(never),
                  nodes=[QuantitativePlace("Feed", "whole", 3)])
    assert enabling(net) == (False, 0) and asked == []


async def test_a_guard_of_a_read_where_an_amount_is_put_sees_it_coming():
    def roomy(gauge: AmountArc) -> bool:
        return gauge.level.coming == 3

    net = NetOperations.build([QuantitativePlace("Vat", "whole", 10), QuantitativePlace("Tank", "whole", 2, capacity=9), Transition(
        "Draw", None, binding_function=giving({"x": 3}), guard=Guards.function(roomy),
        inputs=[Arcs.take("vat", "Vat", amount="x"), Arcs.read("gauge", "Tank", amount=1)],
        outputs=[Arcs.output("tank", "Tank", amount="x")],
    )])
    assert enabling(net) == (True, 1)


async def test_no_guard_is_asked_of_an_amount_that_does_not_fit():
    asked: list = []

    def small(x: int) -> bool:
        asked.append(x)
        return False

    for declared in ({"vat": 3}, {"take": {"at_most": 3}}, {"tank": {"capacity": 3}}):
        net = drawing(giving({"x": 4}), guard=Guards.function(small), **declared)
        assert enabling(net) == (False, 0) and held_back(net) is not None and asked == []


async def test_a_priority_and_the_transition_function_are_handed_the_amount_and_its_arc():
    seen: list = []

    def as_much(x: int, vat: AmountArc) -> float:
        assert vat.arc_amount == x
        return x

    def pour(x: int, vat: AmountArc) -> None:
        seen.append((x, vat))

    net = drawing(giving({"x": 4}), take={"at_most": 5}, body=pour, inline=True, priority=Priorities.function(as_much))
    assert TransitionStatuses.of(net, "Draw").priority == 4
    await NetOperations.fire(net, "Draw")
    assert seen == [(4, AmountArc(arc_amount=4, level=Level(amount=6), at_most=5))], "the level as the firing's own take leaves it"


# --- how often it is asked ---


@pytest.mark.counts_calls
async def test_it_is_asked_once_until_a_figure_it_was_handed_changes():
    asked: list = []
    net = drawing(giving({"x": 2}, asked), auto_concurrency=1, waits_for_launch=True)
    for _ in range(3):
        assert enabling(net) == (True, 1)
    held_back(net)
    assert len(asked) == 1
    await NetOperations.fire(net, "Draw")
    assert len(asked) == 1, "the firing takes the answer that was kept"
    await NetOperations.launch(net, "Draw")
    assert enabling(net) == (True, 1)
    assert [each.level.out for each in asked] == [0, 0] and asked[1].level.amount == 8


@pytest.mark.counts_calls
async def test_it_is_asked_again_as_a_landing_changes_only_what_is_out():
    asked: list = []
    net = drawing(giving({"x": 2}, asked), nodes=[
        Transition("Drip", None, waits_for_launch=True, inputs=[Arcs.take("drop", "Vat", amount=1)]),
    ])
    await NetOperations.fire(net, "Drip")
    assert enabling(net) == (True, 1)
    before = len(asked)
    await NetOperations.launch(net, "Drip")
    assert enabling(net) == (True, 1)
    assert len(asked) == before + 1 and [each.level.out for each in asked[-2:]] == [1, 0]
    assert asked[-1].level.amount == asked[-2].level.amount == 9


@pytest.mark.counts_calls
async def test_it_is_asked_once_for_two_transitions_that_share_it_where_the_limits_are_the_same():
    for mosts, times in (((5, 5), 1), ((5, 6), 2)):
        asked: list = []
        shared = giving({"x": 2}, asked)
        net = NetOperations.build([QuantitativePlace("Vat", "whole", 10), *(
            Transition(f"T{at}", None, binding_function=shared, inputs=[Arcs.take("vat", "Vat", amount="x", at_most=most)])
            for at, most in enumerate(mosts)
        )])
        assert all(status.enabling.enabled for status in TransitionStatuses.of_net(net).values())
        assert len(asked) == times


async def test_it_is_not_asked_while_a_fixed_amount_of_its_transition_does_not_fit():
    asked: list = []
    net = drawing(giving({"x": 1}, asked), others=[Arcs.take("fed", "Feed", amount=5)], nodes=[QuantitativePlace("Feed", "whole", 3)])
    assert enabling(net) == (False, 0)
    assert held_back(net) == HeldBack(limit="minimum", arc="fed", place="Feed", asked=5, had=3)
    assert asked == []


@pytest.mark.counts_calls
async def test_what_holds_it_back_is_told_without_asking_again():
    asked: list = []
    net = drawing(giving({"x": 12}, asked))
    assert enabling(net) == (False, 0) and held_back(net) is not None
    with pytest.raises(NotEnabledError):
        await NetOperations.fire(net, "Draw")
    assert len(asked) == 1


async def test_a_net_that_checks_what_it_keeps_finds_a_function_that_answers_otherwise():
    answers = [2]

    def ask(vat: AmountArc) -> dict:
        return {"x": answers[0]}

    net = drawing(BindingFunctions.function(ask))
    NetOperations.check_kept_answers(net)
    assert enabling(net) == (True, 1)
    answers[0] = 3
    with pytest.raises(KeptAnswerError, match="its binding was kept as"):
        enabling(net)


# --- what a firing holds ---


@pytest.mark.counts_calls
async def test_the_enabling_degree_counts_each_firing_with_the_amount_given_it():
    seen: list = []

    def half(vat: AmountArc) -> Optional[dict]:
        seen.append(vat.level.available)
        return {"x": (vat.level.available + 1) // 2} if vat.level.available else None

    net = drawing(BindingFunctions.function(half), 10, auto_concurrency=9, waits_for_launch=True)
    assert enabling(net) == (True, 4) and seen == [10, 5, 2, 1, 0]
    for expected in ((5, 5, 0), (2, 8, 0)):
        await NetOperations.fire(net, "Draw")
        assert figures(net, "Vat") == expected


@pytest.mark.counts_calls
async def test_each_firing_keeps_the_amount_it_was_given_through_every_try_and_is_asked_no_more():
    asked: list = []
    tries: list = []

    def pump(x: int) -> None:
        tries.append(x)
        if len(tries) < 3:
            raise RuntimeError("blocked")

    net = drawing(giving({"x": 4}, asked), tank={"capacity": 20}, body=pump, inline=True, tries=3,
                  wait_between_tries=Timings.after(datetime.timedelta(0)), waits_for_launch=True)
    await NetOperations.fire(net, "Draw")
    assert figures(net, "Vat") == (6, 4, 0) and figures(net, "Tank") == (0, 0, 4)
    NestedNets.set_amount(net, "Vat", 1)
    before = len(asked)
    await NetOperations.launch(net, "Draw")
    assert tries == [4, 4, 4] and len(asked) == before
    assert figures(net, "Vat") == (1, 0, 0) and figures(net, "Tank") == (4, 0, 0)


async def test_each_further_firing_is_judged_with_those_before_it_counted():
    for declared, degree in (({"vat": 10}, 2), ({"vat": 40, "tank": {"capacity": 9}}, 2), ({"vat": 40}, 5)):
        assert enabling(drawing(giving({"x": 4}), auto_concurrency=5, **declared)) == (True, degree)


async def test_a_failure_gives_back_what_it_was_given():
    def pump() -> None:
        raise RuntimeError("blocked")

    net = drawing(giving({"x": 0.1}), 0.3, body=pump, inline=True, kind="real", tank={"capacity": 1})
    await NetOperations.fire(net, "Draw")
    assert figures(net, "Vat") == (0.3, 0.0, 0.0) and figures(net, "Tank") == (0.0, 0.0, 0.0)


async def test_the_transition_function_gives_no_result_along_an_arc_of_a_named_amount():
    net = drawing(giving({"x": 1}), body=lambda: Results(tank=2), inline=True)
    fired = await NetOperations.fire(net, "Draw")
    assert fired is not None and fired.outcome is not None and not fired.outcome.landed
    assert "output arc 'tank', which puts the amount 'x', which the binding function gives," in str(fired.outcome.error)


# --- in a run ---


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
async def test_a_run_moves_what_the_function_gives_within_the_room_on_threads_too(mode):
    """Three firings at a time, each on a thread: none takes more than 4, and no more than fits is ever under way."""
    given_in: list = []

    def pump(x: int) -> None:
        given_in.append(x)

    def up_to_4(vat: AmountArc, tank: AmountArc) -> Optional[dict]:
        assert tank.level.room is not None
        return {"x": min(vat.level.available, tank.level.room, 4)}

    net = drawing(BindingFunctions.function(up_to_4), 20, {"at_most": 4}, tank={"capacity": 14}, body=pump, auto_concurrency=3)
    assert (await Runner.run(RunContext(net=net, mode=mode))).counts.landed == 4
    assert sorted(given_in) == [2, 4, 4, 4]
    assert (amount(net, "Vat"), amount(net, "Tank")) == (6, 14)


# --- with a tolerance ---


async def test_an_amount_is_judged_with_its_place_s_tolerance_and_one_that_covers_it_exactly():
    near = {"absolute_tolerance": 0.1}
    assert enabling(drawing(giving({"x": 1.05}), 1, kind="real", limits=near)) == (True, 1)
    assert enabling(drawing(giving({"x": 1.05}), 5, {"at_most": 1}, kind="real", limits=near)) == (True, 1)
    assert enabling(drawing(giving({"x": 0.95}), 5, {"at_least": 1}, kind="real", limits=near)) == (True, 1)
    small = drawing(giving({"x": 0.05}), 0, kind="real", limits=near)
    assert held_back(small) == HeldBack(limit="minimum", arc="vat", place="Vat", asked=0.05, had=0.0), "nothing out of nothing"
    full = drawing(giving({"x": 0.05}), 5, kind="real", tank={"amount": 1.0, "capacity": 1.0, "absolute_tolerance": 0.1})
    assert held_back(full) == HeldBack(limit="room", arc="tank", place="Tank", asked=0.05, had=0.0)


async def test_rounding_alone_holds_nothing_back():
    assert held_back(drawing(giving({"x": 0.1 + 0.2}), 5, {"at_most": 0.3}, kind="real")) is None
    net = drawing(giving({"x": 0.301}), 5, {"at_most": 0.3}, kind="real")
    assert held_back(net) == HeldBack(limit="at_most", arc="vat", place="Vat", asked=0.301, had=0.3)


# --- drawn ---


@pytest.mark.parametrize("take, put, tail, head", [
    ({}, {}, "x", "x"), ({"at_most": 5}, {"at_least": 2}, "x 0..5", "x 2..any"),
    ({"at_least": Parameter("few"), "at_most": Parameter("load")}, {"at_most": 4}, "x <few>..<load>", "x 0..4"),
])
async def test_the_name_and_the_limits_are_drawn_at_the_arc(take, put, tail, head):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import ArcMarks

    for kind in ("whole", "real"):
        net = drawing(giving({"x": 1}), take=take, put=put, params={"few": 1, "load": 3}, kind=kind)
        edges = RustworkxGraph.from_net(net).edges()
        written = [
            f'"{words}"' if kind == "whole" else f'"{words}"'.replace("0..5", "0.0..5.0").replace("2..", "2.0..").replace("0..4", "0.0..4.0")
            for words in (tail, head)
        ]
        assert [ArcMarks.of_edge(edge)[end] for edge, end in zip(edges, ("taillabel", "headlabel"))] == written


async def test_an_arc_that_may_take_nothing_makes_its_transition_a_source():
    from petritype.core.net_components import NetCheck

    with pytest.raises(ValueError, match="Source transitions .* Draw"):
        NetCheck.assert_no_source_transitions(drawing(giving({"x": 1})))
    NetCheck.assert_no_source_transitions(drawing(giving({"x": 1}), take={"at_least": 1}))
