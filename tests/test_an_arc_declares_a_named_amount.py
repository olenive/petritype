"""An arc that takes from a quantitative place, or puts into one, may name its amount,
``amount="extent"``: a binding function gives it, several arcs of one transition may name one amount and
then move the same, and each may declare the least and the most one firing moves through it. What may
not be is refused as the net is built, or as a parameter is set, with every reason
(rules/quantitative-places.md)."""

import re
from typing import Any, Optional

import pytest

from petritype import (
    AmountArc, Arcs, BindingFunctions, Candidates, Level, Net, NetJson, NetOperations, Parameter, PetritypeError, Place,
    QuantitativePlace, Transition,
)
from petritype.core.net_components import NetParams

FEW, LOAD = Parameter("few"), Parameter("load")


def gives(vat: Any) -> dict:
    return {"extent": 1}


def fills(back: Any) -> dict:
    return {"extent": 1}


GIVES = BindingFunctions.function(gives)


def flowing(take: Optional[dict] = None, put: Optional[dict] = None, kind: Any = "whole", into: Any = None, function: Any = None,
            binding_function: Any = GIVES, params: Optional[dict] = None, limits: Optional[dict] = None, others: Any = (),
            **declared: Any) -> Net:
    """``Flow`` moves the amount ``extent`` from ``Vat`` into ``Pipe``, with the limits given."""
    return NetOperations.build([
        QuantitativePlace("Vat", kind, 9, **({"capacity": 10, "minimum": 1} if limits is None else limits)),
        QuantitativePlace("Pipe", into or kind), Place("Orders", str),
        Transition("Flow", function, binding_function=binding_function, **declared,
                   inputs=[Arcs.take("vat", "Vat", **{"amount": "extent", **(take or {})}), *others],
                   outputs=[Arcs.output("pipe", "Pipe", **{"amount": "extent", **(put or {})})]),
    ], params=params)


def refusal(**declared: Any) -> str:
    with pytest.raises(ValueError) as refused:
        flowing(**declared)
    return str(refused.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]


VAT = "input arc 'vat' of transition 'Flow' on place 'Vat': "
PIPE = "output arc 'pipe' of transition 'Flow' on place 'Pipe': "


# --- what may be declared ---


@pytest.mark.parametrize("take, put, kind, params", [
    ({}, {}, "whole", None), ({"at_least": 1, "at_most": 5}, {}, "whole", None), ({}, {"at_least": 0, "at_most": 5}, "real", None),
    ({"at_least": 0.5}, {"at_most": 0.5}, "real", None), ({"at_most": 9}, {}, "whole", None),
    ({"at_least": FEW, "at_most": LOAD}, {"at_least": 1}, "whole", {"few": 0, "load": 4}),
    ({"at_most": LOAD}, {"at_least": FEW}, "real", {"few": 1.5, "load": 1.5}),
])
def test_an_arc_names_its_amount_and_declares_a_least_and_a_most_each_a_number_or_a_net_parameter(take, put, kind, params):
    [flow] = flowing(take, put, kind, params=params).transitions
    [vat], [pipe] = flow.inputs, flow.outputs
    assert (vat.amount, vat.at_least, vat.at_most) == ("extent", take.get("at_least", 0), take.get("at_most"))
    assert (pipe.amount, pipe.at_least, pipe.at_most) == ("extent", put.get("at_least"), put.get("at_most"))


def test_an_arc_of_a_fixed_amount_declares_no_limits():
    always = "which go with an amount chosen at each firing: an arc that moves a fixed amount always moves that much"
    for declared, said in (({"at_least": 1, "at_most": 3}, f"it declares at_least, at_most, {always}"),
                           ({"at_most": 3}, f"it declares at_most, {always.replace('go', 'goes', 1)}")):
        assert refusal(take={"amount": 2, **declared}) == VAT + said
        assert refusal(put={"amount": 2, **declared}) == PIPE + said


# --- the limits ---


TAKES = "more than the capacity 10 less the minimum 1: no firing could take it"


@pytest.mark.parametrize("take, params, words", [
    ({"at_most": 10}, None, f"the at_most is 10, {TAKES}"),
    ({"at_least": 10}, None, f"the at_least is 10, {TAKES}"),
    ({"at_most": 0}, None, "the at_most is 0: an arc's most is above 0"),
    ({"at_least": -1}, None, "the at_least is -1: an arc takes 0 or more"),
    ({"at_least": 0.5, "at_most": True}, None, "the at_least is 0.5, a float, not a whole number, which is an int; also, "
     f"{VAT}the at_most is a bool, not a whole number"),
    ({"at_most": "any"}, None, "the at_most is a str, not a whole number"),
    ({"at_least": 3, "at_most": 2}, None, "the at_least is 3, above the at_most 2"),
    ({"at_least": FEW, "at_most": 2}, {"few": 3}, "the at_least from parameter 'few' is 3, above the at_most 2"),
    ({"at_most": LOAD}, {"load": 10}, f"the at_most from parameter 'load' is 10, {TAKES}"),
    ({"at_most": LOAD}, {"load": 2.5}, "the at_most from parameter 'load' is 2.5, a float, not a whole number, which is an int"),
    ({"at_least": FEW, "at_most": LOAD}, None, "the at_least is read from parameter 'few', which is no parameter of the net; "
     f"also, {VAT}the at_most is read from parameter 'load', which is no parameter of the net"),
])
def test_limits_no_firing_could_meet_are_refused_telling_every_reason(take, params, words):
    assert refusal(take=take, params=params) == VAT + words


def test_a_most_the_place_could_never_hold_is_refused_of_an_arc_that_puts():
    with pytest.raises(ValueError, match=re.escape(
        "output arc 'back' of transition 'Fill' on place 'Vat': the at_most is 10, more than the capacity 10 less the minimum 1: "
        "it would fit only while the place stands below its minimum"
    )):
        NetOperations.build([QuantitativePlace("Vat", "whole", 9, capacity=10, minimum=1), Transition(
            "Fill", None, binding_function=BindingFunctions.function(fills), outputs=[Arcs.output("back", "Vat", amount="extent", at_most=10)],
        )])


def test_a_least_that_is_a_net_parameter_is_not_compared_with_what_the_place_holds():
    net = flowing({"at_least": FEW}, params={"few": 10})
    NetParams.set(net, "few", 40)


def test_the_most_is_more_than_the_tolerance():
    assert refusal(take={"at_most": 0.1}, kind="real", limits={"absolute_tolerance": 0.1}) == (
        f"{VAT}the at_most 0.1 is no more than the absolute tolerance 0.1 of quantitative place 'Vat', and so is nothing there"
    )


# --- several arcs that name one amount ---


TOGETHER = (
    "transition 'Flow' moves the amount 'extent' along input arc 'vat', with an at_least of 3, and output arc 'pipe', with an "
    "at_most of 2, so nothing could ever move"
)


def test_a_net_in_which_the_limits_of_the_arcs_that_share_an_amount_cannot_all_be_met_is_refused():
    assert refusal(take={"at_least": 3}, put={"at_most": 2}) == TOGETHER
    assert refusal(take={"at_least": FEW}, put={"at_most": LOAD}, params={"few": 3, "load": 2}) == TOGETHER
    assert refusal(take={"at_most": 1.5}, put={"at_least": 2}, kind="real") == (
        "transition 'Flow' moves the amount 'extent' along output arc 'pipe', with an at_least of 2.0, and input arc 'vat', with "
        "an at_most of 1.5, so nothing could ever move"
    )
    flowing({"at_least": 2}, {"at_most": 2})


def test_one_amount_is_of_one_kind():
    assert refusal(into="real") == (
        "transition 'Flow' moves the amount 'extent' along input arc 'vat', at a place of whole numbers, and output arc 'pipe', "
        "at a place of real numbers: one amount is of one kind"
    )


# --- a set, and a load ---


@pytest.mark.parametrize("name, value, why", [
    ("few", 5, TOGETHER.replace("of 3", "of 5").replace("of 2", "of 4")),
    ("load", 1, TOGETHER.replace("of 3", "of 2").replace("of 2,", "of 1,", 1).replace("at_least of 1", "at_least of 2")),
    ("few", -1, f"{VAT}the at_least from parameter 'few' is -1: an arc takes 0 or more"),
    ("load", 0, f"{PIPE}the at_most from parameter 'load' is 0: an arc's most is above 0"),
])
def test_a_set_that_would_cause_any_of_these_is_refused_at_once(name, value, why):
    net = flowing({"at_least": FEW}, {"at_most": LOAD}, params={"few": 2, "load": 4})
    with pytest.raises(PetritypeError) as refused:
        NetParams.set(net, name, value)
    assert dict(net.params) == {"few": 2, "load": 4}
    assert str(refused.value).startswith(f"setting parameter {name!r} is refused: ")
    assert ("so nothing could ever move" in str(refused.value)) if "nothing could" in why else (why in str(refused.value))


def test_a_set_of_a_most_above_what_the_place_holds_is_refused():
    net = flowing({"at_most": LOAD}, params={"load": 4})
    with pytest.raises(PetritypeError, match=re.escape(f"{VAT}the at_most from parameter 'load' is 10, {TAKES}")):
        NetParams.set(net, "load", 10)
    NetParams.set(net, "load", 9)


def test_an_arc_whose_own_limits_are_none_is_judged_beside_no_other():
    net = flowing({"at_least": FEW, "at_most": 5}, {"at_most": 4}, params={"few": 2})
    with pytest.raises(PetritypeError) as refused:
        NetParams.set(net, "few", 6)
    assert str(refused.value).endswith("the at_least from parameter 'few' is 6, above the at_most 5")


def test_a_load_is_judged_by_all_its_parameters_together():
    net, other = (
        flowing({"at_least": FEW}, {"at_most": LOAD}, params=params) for params in ({"few": 1, "load": 2}, {"few": 5, "load": 7})
    )
    saved = NetJson.save(other)
    NetJson.load_into(net, saved)
    assert dict(net.params) == {"few": 5, "load": 7}
    saved["params"] = {"few": 8, "load": 7}
    with pytest.raises(PetritypeError, match="so nothing could ever move"):
        NetJson.load_into(net, saved)
    assert dict(net.params) == {"few": 5, "load": 7}


# --- who gives it ---


def test_a_named_amount_no_binding_function_gives_is_refused():
    said = "transition 'Flow' names the amount 'extent', along input arc 'vat' and output arc 'pipe'"
    assert refusal(binding_function=None) == (
        f"{said}, and has no binding function to give it: declare one, BindingFunctions.function(f), whose answer gives it by name"
    )
    slips = [Arcs.take("orders", "Orders", list_of="all")]

    def flow(orders: list[str]) -> None:
        return None

    for made in (BindingFunctions.declaration_order(), BindingFunctions.even_shares("orders"), BindingFunctions.as_much_as_fits("orders")):
        assert refusal(binding_function=made, others=slips, function=flow) == (
            f"{said}, and its binding function {made.function!r} gives no such amount: it decides arcs that take all tokens"
        )


# --- its name ---


def test_an_amount_s_name_is_no_other_argument_s():
    otherwise = "a function is handed one argument by that name. Name one of them otherwise"
    assert refusal(take={"amount": "vat"}, put={"amount": "vat"}) == (
        f"transition 'Flow' names an amount 'vat' as its input arc 'vat' is named: {otherwise}"
    )
    assert refusal(params={"extent": 2}) == (
        f"transition 'Flow' names an amount 'extent' as the net parameter 'extent' is named: {otherwise}"
    )

    def flow(extent: int) -> None:
        return None

    assert refusal(function=flow, kwargs={"extent": 2}) == (
        f"transition 'Flow' names an amount 'extent' as its constant 'extent' is named: {otherwise}"
    )
    assert refusal(take={"amount": "firing"}, put={"amount": "firing"}) == (
        f"transition 'Flow' names an amount 'firing' as the argument by which a transition function asks for its firing is named: "
        f"{otherwise}"
    )
    assert refusal(take={"amount": "any"}, put={"amount": 1}).startswith(
        f"{VAT}the amount is \"any\", which names none: declare a number, amount=2, or a name"
    )
    assert refusal(take={"amount": ""}, put={"amount": 1}).startswith(f"{VAT}the amount is \"\", which names none")


# --- what a function may ask for ---


def refused_function(ask: Any, kind: Any = "real", **declared: Any) -> str:
    return refusal(binding_function=BindingFunctions.function(ask), kind=kind, **declared)


def test_a_binding_function_is_handed_an_arc_there_as_an_amount_arc_of_the_place_s_kind():
    def right(vat: AmountArc[float], pipe: AmountArc[float], few: float) -> dict:
        return {}

    def anything(vat: Any) -> dict:
        return {}

    for function in (right, anything):
        flowing(kind="real", binding_function=BindingFunctions.function(function), params={"few": 1.0})

    def level(vat: Level[float]) -> dict:
        return {}

    def whole(pipe: AmountArc) -> dict:
        return {}

    since = "must be annotated AmountArc[float], since the place holds a real number"
    assert refused_function(level) == f"{VAT}argument 'vat' of the binding function 'level' {since}; it has Level[float]"
    assert refused_function(whole) == f"{PIPE}argument 'pipe' of the binding function 'whole' {since}; it has AmountArc"


def test_it_is_handed_no_candidates_there():
    def picks(vat: Candidates[float]) -> dict:
        return {}

    assert refused_function(picks) == (
        f"{VAT}the binding function 'picks' of its transition asks for it as Candidates, and an amount has no tokens to choose "
        f"among: annotate it AmountArc[float]"
    )


def test_it_is_not_handed_the_amount_it_gives():
    def itself(extent: float) -> dict:
        return {}

    assert refused_function(itself) == (
        "the binding function 'itself' of transition 'Flow' asks for 'extent', an amount it gives: it answers it by that name, and "
        "is handed the arcs that move it"
    )


def test_it_is_handed_no_survey_that_its_own_answer_changes():
    def look(rest: AmountArc) -> dict:
        return {}

    assert refused_function(look, "whole", others=[Arcs.read("rest", "Vat", amount="all")]) == (
        "input arc 'rest' of transition 'Flow' on place 'Vat': the binding function 'look' of its transition asks for it, a "
        "survey arc, where input arc 'vat' takes the amount 'extent': the survey hands what the firing's take leaves, and so what "
        "the function's own answer leaves, which it cannot be handed before it answers"
    )


def test_an_output_arc_and_a_net_parameter_of_one_name_could_be_handed_either():
    def either(pipe: AmountArc) -> dict:
        return {}

    assert refused_function(either, "whole", params={"pipe": 1}) == (
        f"{PIPE}the binding function 'either' of its transition asks for 'pipe', which names a parameter of the net too, so it "
        f"could be handed either: name the arc or the parameter otherwise"
    )


def test_a_transition_function_a_guard_and_a_priority_may_ask_for_a_named_amount():
    from petritype import Guards, Priorities

    def flow(extent: float, vat: AmountArc[float]) -> None:
        return None

    def enough(extent: float) -> bool:
        return True

    def most(extent: float) -> float:
        return extent

    flowing(kind="real", function=flow, guard=Guards.function(enough), priority=Priorities.function(most))

    def wrong(extent: str) -> None:
        return None

    assert refusal(kind="real", function=wrong) == (
        "argument 'extent' of the transition function of transition 'Flow' is the amount 'extent', a real number, and must be "
        "annotated float; it has str"
    )
