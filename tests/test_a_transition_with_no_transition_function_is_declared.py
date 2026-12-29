"""What a transition with no transition function may declare is judged as it is made: it moves an
amount, leaves nothing to a function, and declares nothing that goes with one. Every reason is told
at once, each naming the transition and what it declares."""

import datetime
from typing import Any

import pytest

from petritype import (
    Arcs, NetOperations, Place, Placement, Placements, QuantitativePlace, Timings, Transition,
)

TAKE, PUT = Arcs.take("water", "Well", amount=1), Arcs.output("rain", "Butt", amount=1)


def refusal(**declared: Any) -> str:
    with pytest.raises(ValueError) as refused:
        Transition("Pump", None, **{"inputs": [TAKE], **declared})
    return str(refused.value).split("Value error, ", 1)[1].split(" [type=", 1)[0]


def placed(result: Any) -> Placement:
    return Placement([])


BUT = "but it has no transition function"
DECLARED = [
    ({"real_time_limit": 2}, f"transition 'Pump' declares real_time_limit=2.0, {BUT} to limit"),
    ({"net_time_deadline": Timings.after(datetime.timedelta(hours=1))},
     f"transition 'Pump' declares a net_time_deadline, {BUT} to end by it"),
    ({"tries": 1}, f"transition 'Pump' declares tries=1, {BUT} to try"),
    ({"tries": 3}, f"transition 'Pump' declares tries=3, {BUT} to try"),
    ({"wait_between_tries": Timings.after(datetime.timedelta(hours=1))},
     f"transition 'Pump' declares a wait_between_tries, {BUT} to try again"),
    ({"switched_off_when_failed": True}, f"transition 'Pump' declares switched_off_when_failed=True, {BUT} that could fail"),
    ({"switched_off_when_failed": False}, f"transition 'Pump' declares switched_off_when_failed=False, {BUT} that could fail"),
    ({"per_thread": 4}, f"transition 'Pump' declares per_thread=4, {BUT} to run on a thread"),
    ({"inline": True}, f"transition 'Pump' declares inline=True, {BUT} to run"),
    ({"placement_function": Placements.function(placed, name="by post")},
     f"transition 'Pump' declares the placement function 'by post', {BUT} whose result it would place"),
    ({"kwargs": {"gain": 2, "unit": "l"}}, f"transition 'Pump' declares the constants 'gain', 'unit', {BUT} to hand them to"),
    ({"kwargs": {"gain": 2}}, f"transition 'Pump' declares the constant 'gain', {BUT} to hand it to"),
]


@pytest.mark.parametrize("declared, words", DECLARED)
def test_what_goes_with_a_function_is_refused(declared, words):
    assert refusal(**declared) == words


def test_every_reason_is_told_at_once():
    everything = {name: value for declared, _words in reversed(DECLARED) for name, value in declared.items()}
    said = refusal(
        **everything, inputs=[Arcs.take("van", "Vans", reaches=["Boot"])], outputs=[Arcs.output("slip", "Slips")],
    )
    first = {next(iter(declared)): words for declared, words in DECLARED
             if all(everything[name] == value for name, value in declared.items())}
    assert said.split("; also, ") == [
        "transition 'Pump' has no transition function, and none of its arcs takes or puts an amount: only one that moves an "
        "amount may have none",
        *(first.pop(name) for name in (
            "net_time_deadline", "wait_between_tries", "placement_function", "real_time_limit", "tries", "inline", "per_thread", "switched_off_when_failed", "kwargs",
        )),
        "input arc 'van' of transition 'Pump' on place 'Vans' declares a reach, and the transition has no transition "
        "function to change a net it takes",
        "output arc 'slip' of transition 'Pump' to place 'Slips' declares no amount, and the transition has no transition "
        "function to give what goes along it",
    ]
    assert first == {}


def test_what_it_waits_for_when_it_fires_and_which_fires_first_are_its_own_to_declare():
    transition = Transition(
        "Pump", None, None, None, 2.0, "Garden", inputs=[TAKE], outputs=[PUT], auto_concurrency=3, waits_for_launch=True,
        timing=Timings.after(datetime.timedelta(minutes=1)), inline=False, per_thread=1,
    )
    assert transition.function is None and not transition.inline


def test_reading_an_amount_moves_none():
    said = refusal(inputs=[Arcs.read("gauge", "Well", amount=1), Arcs.read("rest", "Well", amount="all"),
                           Arcs.inhibit("full", "Butt", amount=3), Arcs.take("order", "Orders")])
    assert said == (
        "transition 'Pump' has no transition function, and none of its arcs takes or puts an amount: only one that moves an "
        "amount may have none"
    )


def test_an_output_arc_of_tokens_and_one_left_to_a_function_are_refused_alike():
    for arc in (Arcs.output("slip", "Slips"), Arcs.output("slip", "Slips", at_least=0, at_most=2),
                Arcs.output("slip", "Slips", passes_on="order")):
        assert refusal(inputs=[TAKE, Arcs.take("order", "Orders")], outputs=[arc]) == (
            "output arc 'slip' of transition 'Pump' to place 'Slips' declares no amount, and the transition has no "
            "transition function to give what goes along it"
        )


def test_the_function_is_left_out_by_name_and_not_by_silence():
    with pytest.raises(ValueError, match="function\n  Field required"):
        Transition("Pump", inputs=[TAKE])  # type: ignore[call-arg]


def test_a_batch_transition_that_moves_an_amount_may_have_none():
    assert Transition("Pump", None, batch=True, inputs=[TAKE]).function is None


def test_a_copy_with_a_function_is_judged_anew():
    pump = Transition("Pump", None, inputs=[TAKE])
    assert pump.model_copy(update={"function": lambda: None, "tries": 3}).tries == 3
    with pytest.raises(ValueError, match="declares tries=3, but it has no transition function"):
        pump.model_copy(update={"tries": 3})


def test_the_drawing_names_no_function_and_nothing_the_net_says_of_a_failure():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz

    waiting = Transition("Pump", None, inputs=[TAKE], waits_for_launch=True)
    assert NodeLabel.default_transition(waiting) == "Pump\nwaits for launch"
    assert NodeLabel.transition_rows(waiting)[1] == (
        "waits for launch", "a firing chosen is reserved, its amounts and tokens taken, and lands once it is launched",
    )
    net = NetOperations.build([
        QuantitativePlace("Well", "whole", 9), Place("Slips", str), Transition("Pump", None, inputs=[TAKE]),
        Transition("Note", lambda: "slip", outputs=[Arcs.output("slip", "Slips")]),
    ], tries=3, switched_off_when_failed=True)
    source = RustworkxToGraphviz.dot_source(
        RustworkxGraph.from_net(net), *RustworkxToGraphviz.activation_coloured_attr_functions(net),
    )
    assert 'label="Pump"' in source and "tries 3" in source and "switched off when failed" in source, (
        "Note's box tells them"
    )
