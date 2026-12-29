"""What is wrong with one arc is told in the order the arc is declared (``rules/nets-and-tokens.md`` 2):
its name, its place, how many, which ones, whether it cancels what is reserved, what it reaches,
what it shares with another arc on its place, and what a function gives it or asks of it. So it is
of an arc as it is made, of a transition, of a net and of a topology that is read."""

from typing import Any, Callable

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs, BindingFunctions, Filters, Guards, Net, OutputArc, Parameter, Place, QuantitativePlace, Transition,
)
from petritype.core.net_components import InputArc
from petritype.runner import protocol as wire


def told(build: Callable[[], Any]) -> list[str]:
    """Each fault of what ``build`` refuses to make, in the order told."""
    with pytest.raises(ValidationError) as raised:
        build()
    [detail] = raised.value.errors()  # one error, however many faults
    return str(detail["ctx"]["error"]).split("; also, ")


def assert_begin(faults: list[str], begins: list[str]) -> None:
    """Each fault begins with its own of ``begins``, and there are no others."""
    assert [fault[:len(begin)] for fault, begin in zip(faults, begins)] == begins, faults
    assert len(faults) == len(begins), faults


def net(places: list[Any], transitions: list[Transition], **settings: Any) -> Net:
    return Net(places=places, transitions=transitions, **settings)


def nothing() -> None: ...
def takes_one(x: int) -> None: ...
def takes_both(w: int, x: int) -> None: ...
def takes_two(xs: list[int], x: int) -> None: ...


# --- an arc as it is made -------------------------------------------------------------------------------


def test_an_input_arc_tells_what_it_cancels_before_what_it_reaches():
    assert_begin(told(lambda: Arcs.take("", "In", at_least=2, filter=Filters.over_all(all), reaches=["Keg", "Keg"])), [
        "an input arc on 'In' is named by the empty string",
        "input arc '' on 'In' has at_least=2, which goes with list_of=\"all\"",
        "input arc '' on 'In' has the filter over all 'all'",
        "input arc '' on 'In' reaches 'Keg' twice",
    ])
    # No constructor makes an arc that reads and cancels, which a definition can.
    arc = {"name": "x", "place": "In", "does": "read", "list_of": 0, "cancels_reserved": True, "reaches": ["Keg"]}
    assert_begin(told(lambda: InputArc(**arc)), [
        "input arc 'x' on 'In' has list_of=0", "read arc 'x' on 'In' declares cancels_reserved",
        "read arc 'x' on 'In' reaches ['Keg']",
    ])


def test_the_fields_of_an_arc_that_are_refused_come_in_that_order():
    def input_arc() -> Any:
        return InputArc(name="x", place="In", list_of=0.5, filter=len, reaches="Keg", cancels_reserved="yes")

    def output_arc() -> Any:
        return OutputArc(name="y", place="Out", passes_on=3, at_least="one", recheck_limits_when_landing="yes")

    def fields(build: Callable[[], Any]) -> list[str]:
        return [fault.split(":")[0].split(".")[0].split(" of ")[0] for fault in told(build)]

    assert fields(input_arc) == ["list_of", "the filter", "cancels_reserved", "reaches"]
    assert fields(output_arc) == ["at_least", "recheck_limits_when_landing", "passes_on"]


# --- a transition ---------------------------------------------------------------------------------------


def test_an_arc_of_a_batch_transition_tells_how_many_before_what_it_reaches():
    assert_begin(told(lambda: Transition("Work", takes_two, batch=True, inputs=[
        Arcs.take("x", "In", list_of=2), Arcs.take("x", "In", reaches=["Keg"]),
    ])), [
        "transition 'Work' has two input arcs named 'x'",
        "transition 'Work' fires in batches, but input arc 'x' takes one token and declares no list",
        "transition 'Work' fires in batches, but input arc 'x' declares a reach",
    ])


def test_an_arc_of_all_of_a_batch_transition_that_follows_none_tells_how_many_first():
    assert_begin(told(lambda: Transition("Work", takes_two, batch=True, inputs=[
        Arcs.take("x", "In", list_of=2), Arcs.take("x", "In", list_of="all", reaches=[Arcs.reach("Keg", count=1, passes_on="lost")]),
    ])), [
        "transition 'Work' has two input arcs named 'x'",
        "transition 'Work' fires in batches, but input arc 'x' takes all",
        "the reach of 'Keg' on input arc 'x' of transition 'Work' passes on the tokens of input arc 'lost'",
        "the reach of 'Keg' on input arc 'x' of transition 'Work' passes on lost: a reach's number follows",
        "transition 'Work' fires in batches, but input arc 'x' declares a reach",
    ])


def test_an_output_arc_of_a_transition_with_no_function_tells_its_name_then_how_many():
    assert_begin(told(lambda: Transition("Work", None, inputs=[Arcs.take("vat", "Vat", amount=1)], outputs=[
        Arcs.output("y", "Vat", amount=1), Arcs.output("y", "Out", count=Arcs.as_many_as("lost")),
    ])), [
        "transition 'Work' has two output arcs named 'y'",
        "output arc 'y' of transition 'Work' carries as many as input arc 'lost' took",
        "output arc 'y' of transition 'Work' to place 'Out' declares no amount",
    ])


def test_an_arc_of_an_amount_of_a_batch_transition_tells_how_much_before_what_the_guard_asks():
    def asks(x: Any) -> bool: ...

    assert_begin(told(lambda: Transition(
        "Work", nothing, batch=True, guard=Guards.function(asks), inputs=[Arcs.take("x", "Vat", amount="much")],
    )), [
        "transition 'Work' fires in batches, but input arc 'x' names its amount",
        "transition 'Work' fires in batches, but its guard 'asks' names input arc 'x'",
    ])


# --- a net ----------------------------------------------------------------------------------------------


def test_an_input_arc_wrong_in_everything_it_declares():
    """All that a net finds with one input arc but its place, for which alone an arc is told that has none."""
    def work(w: list[int], x: int) -> None: ...

    assert_begin(told(lambda: net([Place("In", int)], [Transition("Work", work, inputs=[
        Arcs.take("w", "In", list_of="all"),
        Arcs.take(
            "x", "In", list_of="all", at_least=Parameter("x"), at_most=3, filter=Filters.equal("colour", 1),
            cancels_reserved=True, reaches=["Keg"],
        ),
    ])], params={"x": 5})), [
        "input arc 'x' of transition 'Work' is named as the net parameter 'x' is",
        "input arc 'x' of transition 'Work' has an at_least",  # its least, 5, is above its most
        "input arc 'x' of transition 'Work': filter 'equal' names key 'colour'",
        "the input arc 'x' from 'In' to transition 'Work' declares cancels_reserved",
        "the input arc 'x' from 'In' to transition 'Work' reaches ['Keg']",
        "transition 'Work' has reset arc 'w' and input arc 'x' on 'In'",
        "input arc 'x' from place 'In' to transition 'Work': argument 'x' must be annotated",
    ])


def test_the_place_an_arc_does_not_have_is_told_after_its_name_and_before_what_the_function_lacks():
    assert_begin(told(lambda: net([], [Transition("Work", nothing, inputs=[Arcs.take("x", "Lost")])], params={"x": 1})), [
        "input arc 'x' of transition 'Work' is named as the net parameter 'x' is", "Input arc references unknown place: Lost",
        "input arc 'x' from place 'Lost' to transition 'Work': the arc hands the transition function its tokens",
    ])


def test_an_output_arc_wrong_in_everything_it_declares():
    """What a function gives an arc is judged only where the arcs share their places as they may."""
    def work(x: int) -> str: ...

    def with_outputs(*outputs: OutputArc) -> Callable[[], Net]:
        places = [Place("In", int, [1]), Place("Out", int, capacity=1)]
        return lambda: net(places, [Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=outputs)])

    room = "output arc 'y' of transition 'Work' to 'Out' carries 2 tokens, but its place has a capacity of 1"
    assert_begin(told(with_outputs(Arcs.output("w", "Out"), Arcs.output("y", "Out", count=2))), [
        room, "transition 'Work' has two output arcs to 'Out' that carry new tokens, 'w' and 'y'",
    ])
    assert_begin(told(with_outputs(Arcs.output("y", "Out", count=2))), [
        room, "Type mismatch for return arc from transition 'Work' to place 'Out'",
    ])


def test_a_weight_and_a_filter_come_before_what_the_function_asks_of_the_arc():
    def work(x: int) -> None: ...

    assert_begin(told(lambda: net([Place("In", int, capacity=1)], [
        Transition("Work", work, inputs=[Arcs.take("x", "In", list_of=2, filter=Filters.equal("colour", 1))]),
    ])), [
        "input arc 'x' from place 'In' to transition 'Work' takes 2 tokens, but its place has a capacity of 1",
        "input arc 'x' of transition 'Work': filter 'equal' names key 'colour'",
        "input arc 'x' from place 'In' to transition 'Work': argument 'x' must be annotated",
    ])


def test_an_arc_of_an_amount_tells_its_name_then_how_much_then_which_and_what_a_function_asks():
    def work(x: int) -> None: ...

    def asks(x: str) -> Any: ...

    assert_begin(told(lambda: net([QuantitativePlace("Vat", "whole", 5, capacity=9), Place("In", int)], [
        Transition("Work", work, binding_function=BindingFunctions.function(asks), inputs=[
            Arcs.read("w", "Vat", amount=1),
            Arcs.read("x", "Vat", amount=20, filter=Filters.equal("colour", 1)),
        ]),
    ], params={"x": 1})), [
        "input arc 'x' of transition 'Work' is named as the net parameter 'x' is",
        "input arc 'x' of transition 'Work' on place 'Vat': ",  # more than the place may hold
        "input arc 'x' of transition 'Work' on place 'Vat': it declares filter, which goes with tokens",
        "transition 'Work' has 2 arcs that read a number at place 'Vat'",
        "input arc 'x' of transition 'Work' on place 'Vat': argument 'x' of the binding function",
    ])


def test_an_amount_with_no_binding_function_is_told_after_how_much_an_arc_moves():
    assert_begin(told(lambda: net([QuantitativePlace("Vat", "whole", 5), QuantitativePlace("Mix", "real", 0.0)], [
        Transition("Work", nothing, inputs=[Arcs.take("vat", "Vat", amount="much")], outputs=[
            Arcs.output("mix", "Mix", amount="much"),
        ]),
    ])), [
        "transition 'Work' moves the amount 'much' along input arc 'vat', at a place of whole numbers",
        "transition 'Work' names the amount 'much'",
    ])


def test_an_amount_left_to_the_function_tells_its_limits_before_what_the_function_returns():
    def work() -> int: ...

    assert_begin(told(lambda: net([QuantitativePlace("Vat", "whole", 0), Place("Out", int)], [
        Transition("Work", work, inputs=[Arcs.take("vat", "Vat", amount=1)], outputs=[
            Arcs.output("y", "Vat", at_least=1, at_most=2, recheck_limits_when_landing=True),
        ]),
    ])), [
        "output arc 'y' of transition 'Work' on place 'Vat': it declares recheck_limits_when_landing",
    ])


def test_a_fault_of_a_guard_that_names_an_arc_comes_after_all_that_arc_declares():
    assert_begin(told(lambda: net([Place("In", int)], [
        Transition("Work", takes_both, guard=Guards.same_key(("x", "size"), ("w", "size")), inputs=[
            Arcs.read("w", "In"), Arcs.take("x", "In", cancels_reserved=True, reaches=["Keg"]),
        ]),
    ])), [
        "the guard of transition 'Work' pairs arc 'w' by key 'size'",
        "the input arc 'x' from 'In' to transition 'Work' declares cancels_reserved",
        "the input arc 'x' from 'In' to transition 'Work' reaches ['Keg']",
        "the guard of transition 'Work' pairs arc 'x' by key 'size'",
    ])


def test_two_faults_of_one_part_of_an_arc_stay_in_the_order_found_and_arcs_in_the_order_declared():
    def work(a: str, b: str) -> None: ...

    assert_begin(told(lambda: net([Place("In", int)], [Transition("Work", work, inputs=[
        Arcs.take("a", "In", cancels_reserved=True), Arcs.take("b", "In", filter=Filters.equal("colour", 1)),
    ])])), [
        "the input arc 'a' from 'In' to transition 'Work' declares cancels_reserved",
        "input arc 'a' from place 'In' to transition 'Work': argument 'a' must be annotated",
        "input arc 'b' of transition 'Work': filter 'equal' names key 'colour'",
        "input arc 'b' from place 'In' to transition 'Work': argument 'b' must be annotated",
    ])


# --- a topology that is read ------------------------------------------------------------------------------


def topology_of(*arcs: dict[str, Any]) -> dict[str, Any]:
    return {
        "places": [
            {"name": "In", "type_name": "int", "serializable": True},
            {"name": "Vat", "quantity": "whole"},
        ],
        "transitions": [{
            "name": "Work", "auto_concurrency": 1, "waits_for_launch": False, "runs": "thread", "per_thread": 1, "priority": 0,
            "tries": 1, "switched_off_when_failed": False, "real_time_limit": 5.0,
        }],
        "arcs": [{"transition": "Work", **arc} for arc in arcs], "tie_break": "first_declared",
    }


def test_an_arc_of_a_topology_tells_its_faults_in_the_same_order():
    arc = {"name": "x", "place": "In", "direction": "in", "does": "read", "transition": "Work"}
    assert_begin(told(lambda: wire.Arc.model_validate({
        **arc, "count": 3, "at_most": 2, "cancels_reserved": True, "chosen_by": "binding_function",
    })), [
        "input arc 'x' reads and has count 3", "input arc 'x' has at_most 2", "input arc 'x' reads and has cancels_reserved",
        "input arc 'x' reads and has chosen_by",
    ])
    fields = told(lambda: wire.Arc.model_validate({
        **arc, "filter": 3, "cancels_reserved": "yes", "reaches": "Keg", "list_of": 0.5, "chosen_by": 3, "passes_on": 4,
    }))
    assert [fault.split(":")[0].split(".")[0] for fault in fields] == [
        "list_of", "passes_on", "filter", "cancels_reserved", "reaches", "chosen_by",
    ]


def test_an_arc_of_an_amount_in_a_topology_tells_how_much_before_what_goes_with_tokens():
    arc = {"name": "x", "place": "Vat", "direction": "in", "does": "take", "transition": "Work"}
    assert_begin(told(lambda: wire.Arc.model_validate({
        **arc, "amount": 0, "at_least": 1, "filter": {"function": "present", "key": "size"},
    })), [
        "input arc 'x' has amount 0", "input arc 'x' has a fixed amount and at_least",
        "input arc 'x' carries an amount and filter, which goes with tokens",
    ])
    assert_begin(told(lambda: wire.Topology.model_validate(topology_of(
        {**arc, "filter": {"function": "present", "key": "size"}},
    ))), [
        "input arc 'x' is on quantitative place 'Vat' and carries no amount",
        "input arc 'x' is on quantitative place 'Vat' and carries filter",
    ])


def test_an_output_arc_of_a_topology_tells_its_limits_before_the_option():
    arc = {"name": "y", "place": "Out", "direction": "out", "transition": "Work"}
    assert_begin(told(lambda: wire.Arc.model_validate({**arc, "count": 0, "recheck_limits_when_landing": True})), [
        "output arc 'y' has count 0", "output arc 'y' has recheck_limits_when_landing",
    ])


def test_the_error_is_of_the_kind_of_the_first_fault():
    """What the function asks of the arc is a ``TypeError`` alone; after another it is told in that one's."""
    def work(x: str) -> None: ...

    def build(**declared: Any) -> Net:
        return net([Place("In", int)], [Transition("Work", work, inputs=[Arcs.take("x", "In", **declared)])])

    with pytest.raises(TypeError, match="^input arc 'x' from place 'In' to transition 'Work': argument 'x' must"):
        build()
    with pytest.raises(ValidationError, match="declares cancels_reserved.*; also, input arc 'x' .*: argument 'x' must"):
        build(cancels_reserved=True)
