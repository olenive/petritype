"""What an arc on a quantitative place may declare is judged as the net is built, telling every
reason at once: a fixed amount a firing could move, nothing that goes with tokens, and nothing
that is not built yet."""

from typing import Any, Optional

import pytest

from petritype import (
    AmountArc, Arcs, BindingFunctions, Candidates, Filters, Guards, InputArc, Key, Level, Net, NetOperations, Parameter,
    Place, Port, QuantitativePlace, SubnetPlace, Transition,
)


def nothing(**_: Any) -> None:
    return None


def refusal(*nodes: Any, **declared: Any) -> str:
    """What building the net is refused with, without what pydantic puts around it."""
    with pytest.raises(ValueError) as refused:
        NetOperations.build(list(nodes), **declared)
    return str(refused.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]


VAT = {"minimum": 1, "capacity": 6}


def refused_at_vat(arc: Any, kind: Any = "whole", **limits: Any) -> str:
    """What one arc on place Vat, or into it, is refused with."""
    side = {"inputs": [arc]} if isinstance(arc, InputArc) else {"outputs": [arc]}
    way = "input" if isinstance(arc, InputArc) else "output"
    said = refusal(QuantitativePlace("Vat", kind, 2, **{**VAT, **limits}), Transition("Pour", nothing, **side))
    before = f"{way} arc 'syrup' of transition 'Pour' on place 'Vat': "
    assert said.startswith(before)
    return said.removeprefix(before)


NUMBER = "declare a number, amount=2"
BAD_AMOUNTS: list[tuple[Any, Any, str]] = [
    ("whole", 0, "the amount is 0: an arc moves more than 0"),
    ("whole", -2, "the amount is -2: an arc moves more than 0"),
    ("whole", 2.0, "the amount is 2.0, a float, not a whole number, which is an int"),
    ("whole", True, "the amount is a bool, not a whole number"),
    ("whole", 2**63, "the amount is 9223372036854775808, past the range of a whole number, 64 bits signed"),
    ("real", float("inf"), "the amount is inf: a real number is finite"),
    ("real", float("nan"), "the amount is nan: a real number is finite"),
    ("real", 2**53 + 1, "the amount is 9007199254740993, an int that no float holds exactly: an int serves for a real number "
                        "only where one does"),
    ("real", -0.0, "the amount is 0.0: an arc moves more than 0"),
    ("whole", Parameter("dose"), "the amount is the net parameter 'dose': an arc declares a number of its own"),
    ("whole", "extent", f"a named amount, 'extent', which a binding function gives, is not built yet: {NUMBER}"),
    ("whole", "all", f"no arc takes all of an amount: {NUMBER}"),
]


@pytest.mark.parametrize("kind, amount, words", BAD_AMOUNTS)
@pytest.mark.parametrize("make", [Arcs.take, Arcs.output])
def test_an_amount_is_a_number_of_the_place_s_kind_above_0(make, kind, amount, words):
    assert refused_at_vat(make("syrup", "Vat", amount=amount), kind) == words.replace(
        "amount=2", "amount=2" if kind == "whole" else "amount=2.0",
    )


def test_an_amount_is_no_more_than_lies_between_the_limits():
    between = "more than the capacity 6 less the minimum 1"
    assert refused_at_vat(Arcs.take("syrup", "Vat", amount=6)) == f"the amount is 6, {between}: no firing could take it"
    assert refused_at_vat(Arcs.output("syrup", "Vat", amount=6)) == (
        f"the amount is 6, {between}: it would fit only while the place stands below its minimum"
    )
    for make in (Arcs.take, Arcs.output):
        assert "more than the capacity 6.0 less the minimum 1.0" in refused_at_vat(
            make("syrup", "Vat", amount=5.000000000000001), "real", tolerance=0.1,
        ), "compared exactly, whatever the tolerance"
        side = "inputs" if make is Arcs.take else "outputs"
        for kind, amount in (("whole", 5), ("real", 5), ("real", 5.0)):
            NetOperations.build([QuantitativePlace("Vat", kind, 2, **VAT), Transition(
                "Pour", nothing, **{side: [make("syrup", "Vat", amount=amount)]},
            )])
        NetOperations.build([QuantitativePlace("Vat", "whole", minimum=1), Transition(
            "Pour", nothing, **{side: [make("syrup", "Vat", amount=2**62)]},
        )])


def test_an_amount_is_more_than_the_tolerance_of_the_place():
    for make in (Arcs.take, Arcs.output):
        assert refused_at_vat(make("syrup", "Vat", amount=0.25), "real", tolerance=0.25) == (
            "the amount 0.25 is no more than the tolerance 0.25 of quantitative place 'Vat', and so is nothing there"
        )
    NetOperations.build([QuantitativePlace("Vat", "real", tolerance=0.25), Transition(
        "Pour", nothing, inputs=[Arcs.take("syrup", "Vat", amount=0.25000000000000006)],
    )])


NOT_BUILT: list[tuple[Any, str]] = [
    (Arcs.output("syrup", "Vat", at_least=0, at_most=2),
     f"an amount left to the transition function is not built yet: {NUMBER}"),
    (Arcs.take("syrup", "Vat", amount=2, at_least=1),
     "it declares at_least, and limits on an arc's amount are not built yet"),
    (Arcs.output("syrup", "Vat", amount=2, at_least=1, at_most=3),
     "it declares at_least, at_most, and limits on an arc's amount are not built yet"),
]


@pytest.mark.parametrize("arc, words", NOT_BUILT)
def test_what_is_not_built_yet_says_so(arc, words):
    assert refused_at_vat(arc) == words


@pytest.mark.parametrize("arc, words", [
    (Arcs.take("syrup", "Vat"), "it declares no amount, and the place holds a number and no tokens: declare one, amount=2"),
    (Arcs.output("syrup", "Vat"), "it declares no amount, and the place holds a number and no tokens: declare one, amount=2"),
    (Arcs.take("syrup", "Vat", list_of="all"), f"no arc takes all of an amount: {NUMBER}"),
    (Arcs.take("syrup", "Vat", amount=2, list_of=1), "it declares list_of, which goes with tokens"),
    (Arcs.take("syrup", "Vat", amount=2, list_of="all", filter=Filters.greater_than("size", 2), reaches=["Door"],
               cancels_reserved=True), "it declares list_of, filter, reaches, cancels_reserved, which go with tokens"),
    (Arcs.output("syrup", "Vat", amount=2, count=2, passes_on="other"), "it declares count, passes_on, which go with tokens"),
])
def test_an_arc_there_declares_an_amount_and_nothing_that_goes_with_tokens(arc, words):
    if getattr(arc, "passes_on", None) is not None:
        with pytest.raises(ValueError, match="passes on the tokens of input arc 'other', which is not an input arc"):
            Transition("Pour", nothing, outputs=[arc])
        arc = arc.model_copy(update={"passes_on": None})
        words = "it declares count, which goes with tokens"
    assert refused_at_vat(arc) == words


def test_every_reason_is_told_at_once_in_the_order_of_the_arcs():
    said = refusal(
        QuantitativePlace("Vat", "whole", 2), Place("Orders", str), Place("Sent", str),
        Transition("Pour", nothing, inputs=[
            Arcs.take("syrup", "Vat", amount=0, list_of=2, at_least=1), Arcs.take("order", "Orders", amount=2),
        ], outputs=[Arcs.output("back", "Vat", amount=1.5), Arcs.output("sent", "Sent", amount=1)]),
        Transition("Look", nothing, inputs=[Arcs.read("syrup", "Vat")]),
    )
    vat, pour = "on place 'Vat'", "of transition 'Pour'"
    assert said.split("; also, ") == [
        f"input arc 'syrup' {pour} {vat}: the amount is 0: an arc moves more than 0",
        f"input arc 'syrup' {pour} {vat}: it declares list_of, which goes with tokens",
        f"input arc 'syrup' {pour} {vat}: it declares at_least, and limits on an arc's amount are not built yet",
        f"input arc 'order' {pour} on place 'Orders': it declares an amount, and the place holds tokens",
        f"output arc 'back' {pour} {vat}: the amount is 1.5, a float, not a whole number, which is an int",
        f"output arc 'sent' {pour} on place 'Sent': it declares an amount, and the place holds tokens",
        f"input arc 'syrup' of transition 'Look' {vat}: it declares no amount, and the place holds a number and no tokens: "
        f"declare one, amount=2, or amount=\"all\" for a survey",
    ]


def test_one_transition_has_one_arc_of_each_way_at_one_place():
    said = refusal(QuantitativePlace("Vat", "whole", 9), Transition(
        "Pour", nothing, inputs=[Arcs.take("a", "Vat", amount=1), Arcs.take("b", "Vat", amount=2)],
        outputs=[Arcs.output("c", "Vat", amount=1), Arcs.output("d", "Vat", amount=2)],
    ))
    assert said == (
        "transition 'Pour' has 2 arcs that take from place 'Vat', 'a', 'b': one transition has one such arc there, of the "
        "whole amount; also, transition 'Pour' has 2 arcs that put into place 'Vat', 'c', 'd': one transition has one such "
        "arc there, of the whole amount"
    )


def test_an_input_arc_and_an_output_arc_of_one_name_share_the_place():
    vat, tank = QuantitativePlace("Vat", "whole", 9), QuantitativePlace("Tank", "whole")
    take = Arcs.take("water", "Vat", amount=1)
    assert refusal(vat, tank, Transition("Pour", nothing, inputs=[take], outputs=[Arcs.output("water", "Tank", amount=1)])) == (
        "transition 'Pour' names 'water' an input arc on place 'Vat' and an output arc on place 'Tank': where an arc moves an "
        "amount, two arcs of one name share their place"
    )
    assert "share their place" in refusal(vat, Place("Slips", str), Transition(
        "Pour", nothing, inputs=[take], outputs=[Arcs.output("water", "Slips", at_least=0, at_most=1)],
    ))
    NetOperations.build([vat, Transition("Pour", nothing, inputs=[take], outputs=[Arcs.output("water", "Vat", amount=1)])])


def test_an_arc_on_a_port_of_a_net_inside_is_not_built_yet():
    def cellar() -> Net:
        return NetOperations.build([QuantitativePlace("Keg", "whole", 3, port=True)])

    for side in ({"inputs": [Arcs.take("beer", Port("Cellar", "Keg"), amount=1)]},
                 {"outputs": [Arcs.output("beer", Port("Cellar", "Keg"), amount=1)]}):
        assert refusal(SubnetPlace("Cellar", cellar()), Transition("Serve", nothing, **side)).endswith(
            "put arc 'beer' of transition 'Serve' on port 'Keg' of subnet place 'Cellar': an arc of one net on an amount "
            "of a net inside it is not built yet"
        )


def test_an_arc_of_an_amount_on_a_place_that_is_not_there_is_refused_as_any():
    assert refusal(Transition("Pour", nothing, inputs=[Arcs.take("syrup", "Vat", amount=1)])).startswith(
        "Input arc references unknown place: Vat",
    )
    assert refusal(Transition("Pour", nothing, outputs=[Arcs.output("syrup", "Vat", amount=1)])).startswith(
        "Output arc references unknown place: Vat",
    )


def test_a_name_that_is_a_net_parameter_s_or_a_constant_s_is_refused():
    vat = QuantitativePlace("Vat", "whole", 3)
    take = Arcs.take("syrup", "Vat", amount=1)
    assert "is named as the net parameter 'syrup' is" in refusal(vat, Transition("Pour", nothing, inputs=[take]), params={"syrup": 1})
    assert "is named as its constant 'syrup' is" in refusal(vat, Transition("Pour", nothing, {"syrup": 1}, inputs=[take]))


def test_no_number_of_tokens_follows_an_amount():
    for declared in ({"count": Arcs.as_many_as("syrup")}, {"passes_on": "syrup"}):
        with pytest.raises(ValueError, match="input arc 'syrup' takes an amount from place 'Vat', not tokens: a number of tokens"):
            Transition(
                "Pour", nothing, inputs=[Arcs.take("syrup", "Vat", amount=1)], outputs=[Arcs.output("out", "Out", **declared)],
            )


def test_an_amount_on_a_batch_transition_is_not_built_yet():
    with pytest.raises(ValueError, match=(
        "transition 'Bottle' fires in batches, but input arc 'syrup', output arc 'crate' move an amount; an amount on a "
        "batch transition is not built yet"
    )):
        Transition("Bottle", nothing, batch=True, inputs=[Arcs.take("syrup", "Vat", amount=1)],
                   outputs=[Arcs.output("crate", "Crates", amount=1)])


def test_a_transition_with_no_transition_function_is_not_built_yet():
    with pytest.raises(ValueError, match="transition 'React' is given no transition function; one with none, which only"):
        Transition("React", None, inputs=[Arcs.take("acid", "Acid", amount=1.0)])  # type: ignore[arg-type]


def test_a_binding_function_that_asks_for_the_arc_and_a_key_of_it_are_refused():
    def share(syrup: Level) -> Optional[dict]:
        return {}

    def refused(binding_function: Any = None, guard: Any = None) -> str:
        return refusal(
            QuantitativePlace("Vat", "whole", 3), Place("Orders", str, keys={"size": Key(len, int)}),
            Transition("Pour", nothing, guard=guard, binding_function=binding_function, inputs=[
                Arcs.take("syrup", "Vat", amount=1), Arcs.take("order", "Orders", list_of=None),
            ]),
        )

    for made in (BindingFunctions.function(share), BindingFunctions.as_much_as_fits("syrup")):
        assert refused(made) == (
            f"input arc 'syrup' of transition 'Pour' on place 'Vat': the binding function '{made.function}' of its transition "
            f"asks for it, and an amount handed to a binding function is not built yet"
        )
    assert refused(guard=Guards.same_key(("order", "size"), ("syrup", "size"))) == (
        "input arc 'syrup' of transition 'Pour' on place 'Vat': the guard of its transition pairs it by key 'size', and an "
        "amount has no key"
    )


def test_a_binding_function_that_asks_for_an_output_arc_of_an_amount_is_refused_as_for_an_input_arc():
    def share(orders: Candidates[str], syrup: Level, mix: Level) -> Optional[dict]:
        return {}

    def pour(orders: list[str]) -> None:
        return None

    def refused(*inputs: Any) -> str:
        return refusal(
            QuantitativePlace("Vat", "whole", 3), QuantitativePlace("Tank", "whole"), Place("Orders", str),
            Transition(
                "Pour", pour, binding_function=BindingFunctions.function(share),
                inputs=[Arcs.take("orders", "Orders", list_of="all"), *inputs],
                outputs=[Arcs.output("syrup", "Vat", amount=1), Arcs.output("mix", "Tank", amount=1)],
            ),
        )

    said = (
        "the binding function 'share' of its transition asks for it, and an amount handed to a binding function is not built yet"
    )
    mix = f"output arc 'mix' of transition 'Pour' on place 'Tank': {said}"
    assert refused() == f"output arc 'syrup' of transition 'Pour' on place 'Vat': {said}; also, {mix}"
    # An input arc of the same name shares the place: the name is told once.
    assert refused(Arcs.take("syrup", "Vat", amount=1)) == (
        f"input arc 'syrup' of transition 'Pour' on place 'Vat': {said}; also, {mix}"
    )


def test_the_transition_function_s_argument_is_an_amount_arc_of_the_place_s_kind():
    def build(kind: Any, hint: Any) -> None:
        def pour(syrup) -> None:
            return None

        pour.__annotations__ = {} if hint is None else {"syrup": hint}
        NetOperations.build([
            QuantitativePlace("Vat", kind, 3), Transition("Pour", pour, inputs=[Arcs.take("syrup", "Vat", amount=1)]),
        ])

    type Syrup = AmountArc[float]
    for kind, hint in (
        ("whole", None), ("whole", Any), ("whole", AmountArc), ("whole", AmountArc[int]), ("whole", AmountArc[int | float]),
        ("real", None), ("real", AmountArc[float]), ("real", Syrup), ("real", AmountArc[int | float]), ("real", Any),
    ):
        build(kind, hint)
    for kind, hint, shown in (
        ("whole", AmountArc[float], "AmountArc"), ("whole", int, "AmountArc"), ("real", AmountArc, "AmountArc[float]"),
        ("real", float, "AmountArc[float]"), ("real", Level[float], "AmountArc[float]"),
    ):
        with pytest.raises(ValueError) as refused:
            build(kind, hint)
        assert (
            f"argument 'syrup' of the transition function must be annotated {shown}, since the place holds a {kind} number; "
            f"it has "
        ) in str(refused.value), (kind, hint)


def test_a_transition_function_need_not_name_the_arc():
    NetOperations.build([
        QuantitativePlace("Vat", "whole", 3), Transition("Pour", lambda: None, inputs=[Arcs.take("syrup", "Vat", amount=1)]),
    ])


def test_an_arc_that_takes_an_amount_counts_as_one_that_takes_for_sure():
    def stage(*extra: Any) -> Net:
        return NetOperations.build([
            QuantitativePlace("Vat", "whole", 3), QuantitativePlace("Tank", "whole"),
            Transition("Pour", nothing, inputs=[Arcs.take("in_", "Vat", amount=1)], outputs=[Arcs.output("out", "Tank", amount=1)]),
            *extra,
        ], expect_acyclic=True)

    stage()
    with pytest.raises(ValueError, match="contains a cycle"):
        stage(Transition("Back", nothing, inputs=[Arcs.take("in_", "Tank", amount=1)], outputs=[Arcs.output("out", "Vat", amount=1)]))
