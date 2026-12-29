"""What an output arc that leaves its amount to the transition function may declare, judged as the
net is built with every reason at once, and how it is drawn: a least, 0 unless given, and a most,
within the limits of its place, and a function that gives the amount by the arc's name."""

from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Net, NetOperations, Parameter, Place, Placement, Placements, Port, QuantitativePlace,
    Results, SubnetPlace, Transition,
)


def gives() -> Results:
    return Results()


def refusal(*nodes: Any, **declared: Any) -> str:
    with pytest.raises(ValueError) as refused:
        NetOperations.build(list(nodes), **declared)
    return str(refused.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]


def built(kind: Any = "whole", function: Any = gives, outputs: Any = (), limits: Optional[dict] = None, **declared: Any) -> Net:
    limits = {"minimum": 1, "capacity": 6} if limits is None else limits
    return NetOperations.build([
        QuantitativePlace("Vat", kind, 1, **limits), Place("Slips", str),
        Transition("Pour", function, outputs=[Arcs.output("mix", "Vat", **declared), *outputs]),
    ], params={"load": 1})


def refused(kind: Any = "whole", function: Any = gives, outputs: Any = (), limits: Optional[dict] = None, **declared: Any) -> str:
    with pytest.raises(ValueError) as met:
        built(kind, function, outputs, limits, **declared)
    said = str(met.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]
    before = "output arc 'mix' of transition 'Pour' on place 'Vat': "
    assert said.startswith(before)
    return said.removeprefix(before)


@pytest.mark.parametrize("kind, declared, limits", [
    ("whole", {"at_most": 5}, None), ("whole", {"at_least": 5, "at_most": 5}, None), ("whole", {"at_least": 0, "at_most": 1}, None),
    ("real", {"at_most": 0.25}, None), ("real", {"at_least": 1, "at_most": 1.5}, None),
    ("whole", {"at_most": "any"}, {}), ("real", {"at_least": 0.5, "at_most": "any"}, {}), ("real", {"at_most": 1e300}, {}),
    ("real", {"at_least": 0.05, "at_most": 0.11}, {"absolute_tolerance": 0.1}), ("whole", {"at_most": 7}, {"minimum": -5, "capacity": 2}),
])
def test_a_least_and_a_most_within_the_limits_are_declared(kind, declared, limits):
    arc = built(kind, limits=limits, **declared).transitions[0].outputs[0]
    assert (arc.at_least, arc.at_most, arc.amount) == (declared.get("at_least"), declared["at_most"], None)


NEVER = "it would fit only while the place stands below its minimum"
KEEPS = "a firing keeps room for the most its transition function may give, so declare a number"
ALSO = "; also, output arc 'mix' of transition 'Pour' on place 'Vat': "


def no_most(least: str) -> str:
    return (
        f"it declares at_least={least} and no at_most: declare a most, a number, at_most=2, or at_most=\"any\" where the "
        f"place has no capacity"
    )


@pytest.mark.parametrize("kind, declared, limits, words", [
    ("whole", {"at_most": 6}, None, f"the at_most is 6, more than the capacity 6 less the minimum 1: {NEVER}"),
    ("whole", {"at_most": "any"}, None, f"the at_most is \"any\", and the place has a capacity of 6: {KEEPS}"),
    ("whole", {"at_most": 2.0}, None, "the at_most is 2.0, a float, not a whole number, which is an int"),
    ("whole", {"at_least": 0.5, "at_most": 7}, None,
     f"the at_least is 0.5, a float, not a whole number, which is an int; also, output arc 'mix' of transition 'Pour' on "
     f"place 'Vat': the at_most is 7, more than the capacity 6 less the minimum 1: {NEVER}"),
    ("whole", {"at_most": 2**63}, {}, "the at_most is 9223372036854775808, past the range of a whole number, 64 bits signed"),
    ("real", {"at_most": 0.0}, None, "the at_most is 0.0: an arc's most is above 0"),
    ("real", {"at_most": -0.5}, None, "the at_most is -0.5: an arc's most is above 0"),
    ("real", {"at_most": float("inf")}, None, "the at_most is inf: a real number is finite"),
    ("real", {"at_least": -0.5, "at_most": 1.0}, None, "the at_least is -0.5: an arc puts 0 or more"),
    ("real", {"at_least": 1.5, "at_most": 1.0}, None, "the at_least is 1.5, above the at_most 1.0"),
    ("real", {"at_least": 8.5, "at_most": 7.5}, None,
     f"the at_most is 7.5, more than the capacity 6.0 less the minimum 1.0: {NEVER}"),
    ("real", {"at_most": 0.1}, {"absolute_tolerance": 0.1},
     "the at_most 0.1 is no more than the absolute tolerance 0.1 of quantitative place 'Vat', and so is nothing there"),
    ("whole", {"at_least": -1, "at_most": 12}, None,
     f"the at_least is -1: an arc puts 0 or more{ALSO}the at_most is 12, more than the capacity 6 less the minimum 1: {NEVER}"),
    ("real", {"at_least": -1, "at_most": 12}, None,
     f"the at_least is -1.0: an arc puts 0 or more{ALSO}the at_most is 12.0, more than the capacity 6.0 less the minimum 1.0: "
     f"{NEVER}"),
    ("whole", {"at_least": -1, "at_most": 0}, None,
     f"the at_least is -1: an arc puts 0 or more{ALSO}the at_most is 0: an arc's most is above 0"),
    ("whole", {"at_most": -3}, {}, "the at_most is -3: an arc's most is above 0"),
    ("whole", {"at_least": 5, "at_most": 3}, None, "the at_least is 5, above the at_most 3"),
    ("whole", {"at_least": 2}, None, no_most("2")),
    ("whole", {"at_least": 0}, {}, no_most("0")),
    ("real", {"at_least": 0.5}, None, no_most("0.5")),
    ("whole", {"at_least": Parameter("load")}, {}, no_most("Parameter('load')")),
    ("whole", {"at_least": -1}, None, f"the at_least is -1: an arc puts 0 or more{ALSO}{no_most('-1')}"),
    ("whole", {"at_least": 7}, None,
     f"the at_least is 7, more than the capacity 6 less the minimum 1: {NEVER}{ALSO}{no_most('7')}"),
])
def test_what_no_firing_could_put_is_refused(kind, declared, limits, words):
    assert refused(kind, limits=limits, **declared) == words


def test_the_range_of_an_arc_into_a_port_is_judged_by_the_place_the_port_is():
    def around(port: str, **declared: Any) -> str:
        inside = NetOperations.build([QuantitativePlace("Vat", "whole", capacity=6, port=True), Place("Slips", str, port=True)])
        return refusal(SubnetPlace("Cellar", inside), Transition("Pour", gives, outputs=[
            Arcs.output("mix", Port("Cellar", port), **declared),
        ]))

    assert around("Vat", at_least=-1, at_most=7).split("; also, ")[1].endswith(
        f"the at_most is 7, more than the capacity 6 less the minimum 0: {NEVER}"
    )
    assert "has at_least=-1; a least is a number of tokens, 0 or more" in around("Slips", at_least=-1, at_most=7)


def test_what_goes_with_tokens_is_refused_beside_it():
    said = refusal(
        QuantitativePlace("Vat", "whole"), Place("Orders", str),
        Transition("Pour", lambda orders: None, inputs=[Arcs.take("orders", "Orders")], outputs=[
            Arcs.output("mix", "Vat", at_most=Arcs.as_many_as("orders")),
        ]),
    )
    assert said == (
        "output arc 'mix' of transition 'Pour' on place 'Vat': the at_most is as many as input arc 'orders' took: an amount "
        "follows no number of tokens"
    )
    passes = refusal(
        QuantitativePlace("Vat", "whole"), Place("Orders", str),
        Transition("Pour", lambda orders: None, inputs=[Arcs.take("orders", "Orders")], outputs=[
            Arcs.output("mix", "Vat", at_most=1, passes_on="orders"),
        ]),
    )
    assert passes.endswith("it declares passes_on, which goes with tokens")


def test_a_float_is_no_limit_of_a_number_of_tokens():
    assert refusal(Place("Slips", str), Transition("Pour", gives, outputs=[
        Arcs.output("slip", "Slips", at_least=0.5, at_most=1.5),
    ])) == "; also, ".join(
        f"output arc 'slip' of transition 'Pour' on place 'Slips': the {name}, a float, and the place holds tokens, whose number "
        f"is an int" for name in ("at_least is 0.5", "at_most is 1.5")
    )


def test_one_such_arc_and_one_of_a_fixed_amount_do_not_share_a_place():
    assert "has 2 arcs that put into place 'Vat', 'mix', 'more'" in refusal(
        QuantitativePlace("Vat", "whole"),
        Transition("Pour", gives, outputs=[Arcs.output("mix", "Vat", at_most=1), Arcs.output("more", "Vat", amount=1)]),
    )


# --- the function that gives it ---


def test_a_function_that_shows_it_gives_no_amount_by_name_is_refused():
    def by_type() -> float:
        return 0.5

    def maybe() -> int | None:
        return None

    def none() -> None:
        return None

    def slip() -> str:
        return "done"

    def either() -> Results | None:
        return None

    def anything() -> Any:
        return None

    def shown(annotation: str) -> str:
        return (
            f"its amount is given by the arc's name, and the transition function's return annotation, {annotation}, shows no "
            f"Results: return Results(mix=...)"
        )

    slips = [Arcs.output("slip", "Slips")]
    assert refused(function=by_type, at_most=2) == shown("float")
    assert refused(function=maybe, at_most=2) == shown("int | None")
    assert refused(function=none, at_least=1, at_most=2) == shown("None")
    assert refused(function=slip, outputs=slips, at_least=1, at_most=2) == shown("str")
    for function, outputs, least in (
        (none, (), None), (none, (), 0), (slip, slips, 0), (either, (), 1), (anything, (), 1), (lambda: None, (), 1),
    ):
        built(function=function, outputs=outputs, at_least=least, at_most=2)


def test_a_placement_function_beside_it_is_refused():
    def order(returned: Any) -> Placement:
        return Placement([])

    said = refusal(QuantitativePlace("Vat", "whole"), Place("Slips", str), Transition(
        "Pour", lambda: "done", placement_function=Placements.function(order),
        outputs=[Arcs.output("mix", "Vat", at_most=1), Arcs.output("slip", "Slips")],
    ))
    assert said == (
        "output arc 'mix' of transition 'Pour' on place 'Vat': its transition has the placement function 'order', which answers "
        "tokens and no amount: declare a number, or no placement function"
    )


def test_a_transition_with_no_function_leaves_nothing_to_one():
    with pytest.raises(ValueError, match="'mix' of transition 'Pour' to place 'Vat' declares no amount, and the transition has no"):
        Transition("Pour", None, inputs=[Arcs.take("water", "Vat", amount=1)], outputs=[Arcs.output("mix", "Vat", at_most=2)])


# --- on a batch transition and at a port ---


def takes_orders(orders: list[str]): ...


def test_on_a_batch_transition_it_is_refused():
    assert refusal(QuantitativePlace("Vat", "whole"), Place("Orders", str), Transition(
        "Pour", takes_orders, batch=True, inputs=[Arcs.take("orders", "Orders", list_of=1)],
        outputs=[Arcs.output("mix", "Vat", at_most=1)],
    )) == (
        "output arc 'mix' of transition 'Pour' on place 'Vat': it leaves its amount to the transition function, and a batch "
        "transition moves fixed amounts, each multiplied by its times: declare a number, amount=2"
    )


def test_at_a_port_of_a_net_inside_it_is_judged_as_at_a_place_of_its_own():
    inner = NetOperations.build([QuantitativePlace("Keg", "whole", port=True, capacity=4)])
    assert "port 'Keg' of subnet place 'Cellar': the at_most is 5, more than the capacity 4" in refusal(
        SubnetPlace("Cellar", inner), Transition("Pour", gives, outputs=[Arcs.output("mix", Port("Cellar", "Keg"), at_most=5)]),
    )


# --- drawn ---


@pytest.mark.parametrize("kind, declared, words", [
    ("whole", {"at_most": 2}, "0..2"), ("whole", {"at_least": 1, "at_most": "any"}, "1..any"),
    ("real", {"at_most": 2}, "0.0..2.0"), ("real", {"at_least": 0.25, "at_most": 1.5}, "0.25..1.5"),
    ("real", {"at_least": 1, "at_most": "any"}, "1.0..any"),
])
def test_its_least_and_its_most_are_written_at_the_place(kind, declared, words):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import ArcMarks

    [edge] = RustworkxGraph.from_net(built(kind, limits={}, **declared)).edges()
    assert ArcMarks.of_edge(edge) == {"headlabel": f'"{words}"'}
