"""What a batch transition may declare on quantitative places is judged as it is made or as the net
is built: arcs of fixed amounts alone, each judged at the least of the batch."""

from typing import Any

import pytest

from petritype import (
    AmountArc, Arcs, BindingFunctions, Guards, InputArc, NetOperations, Place, QuantitativePlace, Transition,
)


def nothing(**_: Any) -> None:
    return None


def nothing_of(order: list[str], **_: Any) -> None:
    return None


def refusal(*nodes: Any) -> str:
    """What building the net is refused with, without what pydantic puts around it."""
    with pytest.raises(ValueError) as refused:
        NetOperations.build(list(nodes))
    return str(refused.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]


def refused(*arcs: Any, **declared: Any) -> str:
    """What making the batch transition ``Bottle`` of ``arcs`` is refused with."""
    with pytest.raises(ValueError) as found:
        bottle(*arcs, **declared)
    return str(found.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]


def bottle(*arcs: Any, function: Any = "given", **declared: Any) -> Transition:
    if function == "given":
        function = nothing_of if any(arc.name == "order" for arc in arcs) else nothing
    return Transition(
        "Bottle", function, inputs=[arc for arc in arcs if isinstance(arc, InputArc)],
        outputs=[arc for arc in arcs if not isinstance(arc, InputArc)], **{"batch": True, **declared},
    )


SYRUP = Arcs.take("syrup", "Vat", amount=3)


# --- accepted ---


@pytest.mark.parametrize("arc", [
    Arcs.output("crate", "Vat", amount=2), Arcs.read("gauge", "Vat", amount=1), Arcs.read("rest", "Vat", amount="all"),
    Arcs.read("rest", "Vat", amount="all", at_least=2), Arcs.inhibit("full", "Vat", amount=8), Arcs.inhibit("full", "Vat"),
])
def test_an_arc_of_a_fixed_amount_stands_beside_one_that_takes_an_amount_or_tokens(arc):
    for taking in (SYRUP, Arcs.take("order", "Orders", list_of=1)):
        net = NetOperations.build([QuantitativePlace("Vat", "whole", 5), Place("Orders", str), bottle(taking, arc)])
        assert net.transitions[0].batch


def test_a_batch_transition_may_have_no_transition_function():
    assert bottle(SYRUP, function=None).batch


# --- refused ---


def test_an_arc_that_takes_a_number_of_tokens_or_an_amount_is_asked_for():
    for arc in (Arcs.read("gauge", "Vat", amount=1), Arcs.output("crate", "Crates", amount=1)):
        assert refused(arc) == (
            "transition 'Bottle' fires in batches, but none of its input arcs takes a number of tokens; its times are "
            "counted in the tokens or the amounts each time takes, so one arc of it at least takes a number, "
            "Arcs.take(..., list_of=n), or a fixed amount, Arcs.take(..., amount=n)"
        )


def test_a_named_amount_is_refused_telling_every_arc():
    assert refused(Arcs.take("syrup", "Vat", amount="x"), Arcs.output("crate", "Crates", amount="x")) == (
        "transition 'Bottle' fires in batches, but input arc 'syrup' and output arc 'crate' name their amount: a batch "
        "firing moves what each arc declares, multiplied by its times, and no binding function gives it an amount. "
        "Declare a number, amount=n"
    )
    assert "but input arc 'syrup' names its amount: a batch" in refused(Arcs.take("syrup", "Vat", amount="x"))


def test_a_binding_function_is_refused_with_the_amount_it_would_give():
    told = refused(
        Arcs.take("syrup", "Vat", amount="x"), binding_function=BindingFunctions.as_much_as_fits("x"),
    )
    assert "a batch transition declares none" in told
    assert told.endswith("; also, input arc 'syrup' names its amount: a batch firing moves what each arc declares, "
                         "multiplied by its times, and no binding function gives it an amount. Declare a number, amount=n")


def test_an_amount_left_to_the_transition_function_is_refused():
    assert refusal(QuantitativePlace("Vat", "whole"), Place("Orders", str), bottle(
        Arcs.take("order", "Orders", list_of=1), Arcs.output("mix", "Vat", at_most=1),
    )) == (
        "output arc 'mix' of transition 'Bottle' on place 'Vat': it leaves its amount to the transition function, and a "
        "batch transition moves fixed amounts, each multiplied by its times: declare a number, amount=2"
    )


def test_a_guard_that_names_an_amount_is_refused():
    def plenty(syrup: AmountArc[int]) -> bool:
        return True

    def every(order: list) -> bool:
        return True

    arcs = SYRUP, Arcs.take("order", "Orders", list_of=1)
    for guard in (Guards.function(plenty), Guards.all_of(Guards.function(every), Guards.function(plenty))):
        assert refused(*arcs, guard=guard) == (
            "transition 'Bottle' fires in batches, but its guard 'plenty' names input arc 'syrup', of an amount: a guard is "
            "asked of each time of a batch firing on its own, and what it would be handed of an amount there is not "
            "settled. Declare at_least on an arc that surveys the place, or a minimum on the place"
        )
    assert bottle(*arcs, guard=Guards.function(every)).guard is not None


@pytest.mark.parametrize("arcs, said", [
    ([SYRUP], "input arc 'syrup' of transition 'Bottle' on place 'Vat': the amount is 3 each time, 12 at its least of 4 "
              "times, more than the capacity 10 less the minimum 0: no firing could take it"),
    ([Arcs.take("order", "Orders", list_of=1), Arcs.output("back", "Vat", amount=3)],
     "output arc 'back' of transition 'Bottle' on place 'Vat': the amount is 3 each time, 12 at its least of 4 times, more "
     "than the capacity 10 less the minimum 0: it would fit only while the place stands below its minimum"),
    ([Arcs.take("syrup", "Vat", amount=2), Arcs.read("gauge", "Vat", amount=3)],
     "transition 'Bottle' takes 2 each time, 8 at its least of 4 times, and reads 3 at place 'Vat', along arcs 'syrup' and "
     "'gauge', more than the capacity 10 in all: no firing could do both"),
    ([Arcs.take("syrup", "Vat", amount=2), Arcs.read("rest", "Vat", amount="all", at_least=3)],
     "transition 'Bottle' surveys at least 3 at place 'Vat', along arc 'rest', where its other arcs there leave no more "
     "than 2 of the capacity 10 at its least of 4 times: no firing could do both"),
])
def test_what_the_least_of_the_batch_could_never_move_is_refused(arcs, said):
    nodes = [QuantitativePlace("Vat", "whole", 5, capacity=10), Place("Orders", str)]
    assert refusal(*nodes, bottle(*arcs, batch_at_least=4)) == said
    NetOperations.build([*nodes, bottle(*arcs, batch_at_least=3)])


def test_a_read_acts_once_and_is_not_multiplied():
    NetOperations.build([
        QuantitativePlace("Vat", "whole", 5, capacity=10), Place("Orders", str),
        bottle(Arcs.take("order", "Orders", list_of=1), Arcs.read("gauge", "Vat", amount=9), batch_at_least=4),
    ])


def test_one_time_s_amount_is_what_the_tolerance_is_compared_with():
    assert "the amount 0.1 is no more than the absolute tolerance 0.1 of quantitative place 'Vat'" in refusal(
        QuantitativePlace("Vat", "real", 1.0, absolute_tolerance=0.1), bottle(Arcs.take("syrup", "Vat", amount=0.1), batch_at_least=5),
    )
