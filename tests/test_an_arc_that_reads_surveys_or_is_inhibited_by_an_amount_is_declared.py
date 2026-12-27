"""What an arc that reads, surveys or is inhibited by an amount may declare is judged as the net is
built, telling every reason at once: ``Arcs.read(..., amount=5)``, ``Arcs.read(..., amount="all")``
and ``Arcs.inhibit(..., amount=5)``."""

import inspect
from typing import Any, Optional

import pytest

from petritype import (
    AmountArc, Arcs, BindingFunctions, Filters, Guards, InputArc, Key, Level, Net, NetOperations, Parameter, Place, Port,
    Priorities, QuantitativePlace, SubnetPlace, Transition,
)


def nothing(**_: Any) -> None:
    return None


def refusal(*nodes: Any, **declared: Any) -> str:
    """What building the net is refused with, without what pydantic puts around it."""
    with pytest.raises(ValueError) as refused:
        NetOperations.build(list(nodes), **declared)
    return str(refused.value).split("Value error, ", 1)[-1].split(" [type=", 1)[0]


VAT = {"minimum": 1, "capacity": 6}


def built(*arcs: InputArc, kind: Any = "whole", outputs: Any = (), **limits: Any) -> Net:
    return NetOperations.build([
        QuantitativePlace("Vat", kind, 2, **{**VAT, **limits}), Transition("Look", nothing, inputs=list(arcs), outputs=list(outputs)),
    ])


def refused(*arcs: InputArc, kind: Any = "whole", **limits: Any) -> str:
    """What arcs of transition Look on place Vat are refused with."""
    return refusal(QuantitativePlace("Vat", kind, 2, **{**VAT, **limits}), Transition("Look", nothing, inputs=list(arcs)))


def refused_alone(arc: InputArc, kind: Any = "whole", **limits: Any) -> str:
    said, before = refused(arc, kind=kind, **limits), "input arc 'gauge' of transition 'Look' on place 'Vat': "
    assert said.startswith(before)
    return said.removeprefix(before)


READ = 'declare a number, amount=2, or amount="all" for a survey'
INHIBITOR = "declare a number, amount=2"


@pytest.mark.parametrize("kind, amount, words", [
    ("whole", 2.0, "the amount is 2.0, a float, not a whole number, which is an int"),
    ("whole", True, "the amount is a bool, not a whole number"),
    ("whole", 2**63, "the amount is 9223372036854775808, past the range of a whole number, 64 bits signed"),
    ("real", float("inf"), "the amount is inf: a real number is finite"),
    ("real", 2**53 + 1, "the amount is 9007199254740993, an int that no float holds exactly: an int serves for a real number "
                        "only where one does"),
    ("whole", Parameter("dose"), "the amount is the net parameter 'dose': an arc declares a number of its own"),
])
@pytest.mark.parametrize("make", [Arcs.read, Arcs.inhibit])
def test_the_amount_is_a_number_of_the_place_s_kind(make, kind, amount, words):
    assert refused_alone(make("gauge", "Vat", amount=amount), kind) == words


@pytest.mark.parametrize("kind, amount, shown", [("whole", 0, "0"), ("whole", -2, "-2"), ("real", -0.0, "0.0")])
def test_the_amount_is_above_0(kind, amount, shown):
    assert refused_alone(Arcs.read("gauge", "Vat", amount=amount), kind) == f"the amount is {shown}: an arc reads more than 0"
    assert refused_alone(Arcs.inhibit("gauge", "Vat", amount=amount), kind) == (
        f"the amount is {shown}: an inhibitor arc's amount is above 0"
    )


def test_neither_amount_is_a_name():
    assert refused_alone(Arcs.read("gauge", "Vat", amount="extent")) == (
        f"the amount is 'extent', and what an arc reads has no name: {READ}"
    )
    assert refused_alone(Arcs.read("gauge", "Vat", amount="extent"), "real").endswith('amount=2.0, or amount="all" for a survey')
    for name in ("extent", "all"):
        assert refused_alone(Arcs.inhibit("gauge", "Vat", amount=name)) == (
            f"the amount is {name!r}, and an inhibitor arc's amount has no name: {INHIBITOR}"
        )


def test_an_amount_read_is_no_more_than_the_capacity_whatever_the_minimum():
    built(Arcs.read("gauge", "Vat", amount=6))
    built(Arcs.read("gauge", "Vat", amount=2**62), capacity=None)
    assert refused_alone(Arcs.read("gauge", "Vat", amount=7)) == "the amount is 7, more than the capacity 6: no firing could read it"
    assert refused_alone(Arcs.read("gauge", "Vat", amount=6.000000000000001), "real", tolerance=0.1) == (
        "the amount is 6.000000000000001, more than the capacity 6.0: no firing could read it"
    ), "compared exactly, whatever the tolerance"
    built(Arcs.inhibit("gauge", "Vat", amount=7))  # an inhibitor arc is not judged against the limits


def test_an_amount_the_tolerance_covers_is_nothing_and_a_least_is_only_a_threshold():
    for make in (Arcs.read, Arcs.inhibit):
        assert refused_alone(make("gauge", "Vat", amount=0.25), "real", tolerance=0.25) == (
            "the amount 0.25 is no more than the tolerance 0.25 of quantitative place 'Vat', and so is nothing there"
        )
    built(Arcs.read("gauge", "Vat", amount="all", at_least=0.25), kind="real", tolerance=0.25)


def test_a_survey_may_declare_a_least_a_number_of_the_place_s_kind_no_more_than_the_capacity():
    for at_least in (None, 0, 6, -3):
        built(Arcs.read("gauge", "Vat", amount="all", at_least=at_least))
    built(Arcs.read("gauge", "Vat", amount="all", at_least=1.5), kind="real")
    for at_least, words in (
        (1.5, "the at_least is 1.5, a float, not a whole number, which is an int"),
        (True, "the at_least is a bool, not a whole number"),
        (Parameter("dose"), "the at_least is the net parameter 'dose': an arc declares a number of its own"),
        (7, "the at_least is 7, more than the capacity 6: no firing could survey it"),
    ):
        assert refused_alone(Arcs.read("gauge", "Vat", amount="all", at_least=at_least)) == words


def test_a_survey_that_declares_no_least_is_told_from_one_that_declares_0():
    plain, nought = Arcs.read("gauge", "Vat", amount="all"), Arcs.read("gauge", "Vat", amount="all", at_least=0)
    assert (plain.at_least, nought.at_least) == (None, 0) and plain != nought
    assert InputArc(name="gauge", place="Vat", does="read", amount="all") == plain
    assert Arcs.read("gauge", "Vat").at_least == 0, "an arc on a place of tokens has the least 0"


def test_the_least_of_an_arc_of_tokens_is_a_whole_number_as_ever():
    for at_least in (1.5, "1", None, True):
        with pytest.raises(ValueError, match="at_least\n  Input should be a valid integer"):
            InputArc(name="slips", place="Slips", list_of="all", at_least=at_least)


def test_an_inhibitor_s_amount_is_1_unless_declared_on_a_whole_place_and_always_declared_on_a_real_one():
    built(Arcs.inhibit("gauge", "Vat"))
    assert refused_alone(Arcs.inhibit("gauge", "Vat"), "real") == (
        "it declares no amount, and a place of real numbers has no unit for an inhibitor arc to count: declare one, amount=2.0"
    )


def test_an_arc_that_reads_declares_its_amount():
    said = "it declares no amount, and the place holds a number and no tokens: declare one, amount=2, or amount=\"all\" for a survey"
    assert refused_alone(Arcs.read("gauge", "Vat")) == said
    assert refused_alone(Arcs.read("gauge", "Vat", list_of="all")) == (
        "a survey of an amount declares amount=\"all\", and list_of goes with tokens"
    )


def test_a_least_goes_with_a_survey_alone():
    for at_least in (0, 1):
        assert refused_alone(Arcs.read("gauge", "Vat", amount=2, at_least=at_least)) == (
            "it declares at_least, which goes with a survey, amount=\"all\""
        )
    assert refused_alone(InputArc(name="gauge", place="Vat", does="inhibit", amount=2, at_least=1)) == (
        "it declares at_least, which goes with a survey, amount=\"all\""
    )


@pytest.mark.parametrize("arc, words", [
    (Arcs.read("gauge", "Vat", amount=2, list_of=1, filter=Filters.greater_than("size", 2)),
     "it declares list_of, filter, which go with tokens"),
    (Arcs.read("gauge", "Vat", amount="all", list_of="all"), "it declares list_of, which goes with tokens"),
    (InputArc(name="gauge", place="Vat", does="read", amount=2, reaches=("Door",), cancels_reserved=True),
     "it declares reaches, cancels_reserved, which go with tokens"),
    (Arcs.inhibit("gauge", "Vat", amount=2, count=1), "it declares count, which goes with tokens"),
    (Arcs.inhibit("gauge", "Vat", count=3), "it declares count, which goes with tokens"),
    (Arcs.inhibit("gauge", "Vat", amount=2, filter=Filters.greater_than("size", 2)), "it declares filter, which goes with tokens"),
])
def test_an_arc_there_declares_nothing_that_goes_with_tokens(arc, words):
    assert refused_alone(arc) == words


def test_an_amount_on_a_place_of_tokens_is_refused():
    for arc in (Arcs.read("gauge", "Slips", amount=2), Arcs.read("gauge", "Slips", amount="all"),
                Arcs.inhibit("gauge", "Slips", amount=2)):
        assert refusal(Place("Slips", str), Transition("Look", nothing, inputs=[arc])) == (
            "input arc 'gauge' of transition 'Look' on place 'Slips': it declares an amount, and the place holds tokens"
        )


def test_what_one_transition_s_arcs_need_together_fits_the_capacity():
    take, read = Arcs.take("syrup", "Vat", amount=3), Arcs.read("gauge", "Vat", amount=3)
    built(take, read)
    assert refused(Arcs.take("syrup", "Vat", amount=4), read) == (
        "transition 'Look' takes 4 and reads 3 at place 'Vat', along arcs 'syrup' and 'gauge', more than the capacity 6 in all: "
        "no firing could do both"
    )
    built(take, Arcs.read("rest", "Vat", amount="all", at_least=3))
    assert refused(take, Arcs.read("rest", "Vat", amount="all", at_least=4)) == (
        "transition 'Look' surveys at least 4 at place 'Vat', along arc 'rest', where its other arcs there leave no more than 3 "
        "of the capacity 6: no firing could do both"
    )
    built(Arcs.take("syrup", "Vat", amount=2), Arcs.read("gauge", "Vat", amount=3), Arcs.read("rest", "Vat", amount="all", at_least=1))
    assert "leave no more than 1 of the capacity 6" in refused(
        Arcs.take("syrup", "Vat", amount=2), Arcs.read("gauge", "Vat", amount=3), Arcs.read("rest", "Vat", amount="all", at_least=2),
    )
    built(Arcs.take("syrup", "Vat", amount=2**40), Arcs.read("gauge", "Vat", amount=2**40), capacity=None)


def test_one_transition_has_one_arc_of_each_kind_at_one_place():
    built(Arcs.take("a", "Vat", amount=1), Arcs.read("b", "Vat", amount=1), Arcs.read("c", "Vat", amount="all"),
          Arcs.inhibit("d", "Vat", amount=5), outputs=[Arcs.output("e", "Vat", amount=1)])
    said = refused(
        Arcs.read("a", "Vat", amount=1), Arcs.read("b", "Vat", amount=2), Arcs.read("c", "Vat", amount="all"),
        Arcs.read("d", "Vat", amount="all"), Arcs.inhibit("e", "Vat"), Arcs.inhibit("f", "Vat", amount=4),
    )
    assert said.split("; also, ") == [
        "transition 'Look' has 2 arcs that read a number at place 'Vat', 'a', 'b': one transition has one such arc there, of the "
        "largest amount",
        "transition 'Look' has 2 arcs that survey place 'Vat', 'c', 'd': one transition has one such arc there",
        "transition 'Look' has 2 arcs that are inhibited by place 'Vat', 'e', 'f': one transition has one such arc there, of the "
        "smallest amount",
    ]


def test_what_arcs_need_together_is_judged_only_of_arcs_that_may_stand_there():
    said = refused(Arcs.take("syrup", "Vat", amount=5), Arcs.read("a", "Vat", amount=6), Arcs.read("b", "Vat", amount=6))
    assert said.startswith("transition 'Look' has 2 arcs that read a number") and "; also, " not in said


def test_every_reason_is_told_at_once():
    assert refused(
        Arcs.read("low", "Vat", amount=0, list_of=2, at_least=1), Arcs.inhibit("full", "Vat", amount=1.5, count=2),
    ).split("; also, ") == [
        "input arc 'low' of transition 'Look' on place 'Vat': the amount is 0: an arc reads more than 0",
        "input arc 'low' of transition 'Look' on place 'Vat': it declares list_of, which goes with tokens",
        "input arc 'low' of transition 'Look' on place 'Vat': it declares at_least, which goes with a survey, amount=\"all\"",
        "input arc 'full' of transition 'Look' on place 'Vat': the amount is 1.5, a float, not a whole number, which is an int",
        "input arc 'full' of transition 'Look' on place 'Vat': it declares count, which goes with tokens",
    ]


def test_an_arc_that_reads_and_an_output_arc_of_one_name_share_the_place():
    assert "where an arc moves an amount, two arcs of one name share their place" in refusal(
        QuantitativePlace("Vat", "whole", 9), QuantitativePlace("Tank", "whole"),
        Transition("Look", nothing, inputs=[Arcs.read("water", "Vat", amount=1)], outputs=[Arcs.output("water", "Tank", amount=1)]),
    )


def test_the_transition_function_s_argument_is_an_amount_arc_of_the_place_s_kind():
    def look(gauge) -> None:
        return None

    for arc in (Arcs.read("gauge", "Vat", amount=2), Arcs.read("gauge", "Vat", amount="all")):
        for kind, hint, shown in (("whole", AmountArc, None), ("real", AmountArc[float], None), ("whole", float, "AmountArc"),
                                  ("real", AmountArc, "AmountArc[float]")):
            look.__annotations__ = {"gauge": hint}
            nodes = [QuantitativePlace("Vat", kind, 2), Transition("Look", look, inputs=[arc])]
            if shown is None:
                NetOperations.build(nodes)
            else:
                assert f"argument 'gauge' of the transition function must be annotated {shown}" in refusal(*nodes)


@pytest.mark.parametrize("kind, amount", [("whole", None), ("whole", 2), ("real", 2.0)])
def test_an_inhibitor_arc_hands_nothing(kind, amount):
    arc = Arcs.inhibit("full", "Vat", amount=amount)

    def look(full: int = 0) -> None:
        return None

    def asks(full: Any) -> bool:
        return True

    def binds(full: Level) -> Optional[dict]:
        return {}

    vat = {"name": "Vat", "kind": kind}
    with pytest.raises(TypeError, match="inhibitor arc"):
        NetOperations.build([QuantitativePlace(**vat), Transition("Look", look, inputs=[arc])])
    assert "asks for 'full', an inhibitor arc, which hands nothing" in refusal(
        QuantitativePlace(**vat), Transition("Look", nothing, inputs=[arc], guard=Guards.function(asks)),
    )
    assert "asks for 'full', an inhibitor arc, which hands nothing" in refusal(
        QuantitativePlace(**vat), Transition("Look", nothing, inputs=[arc], priority=Priorities.function(asks)),
    )
    assert "an inhibitor arc, which hands nothing" in refusal(
        QuantitativePlace(**vat), Transition("Look", nothing, inputs=[arc], binding_function=BindingFunctions.function(binds)),
    )


def test_a_key_of_an_amount_read_and_a_binding_function_that_asks_for_it_as_a_level_are_refused():
    def share(gauge: Level) -> Optional[dict]:
        return {}

    for arc in (Arcs.read("gauge", "Vat", amount=1), Arcs.read("gauge", "Vat", amount="all")):
        nodes = QuantitativePlace("Vat", "whole", 3), Place("Orders", str, keys={"size": Key(len, int)})
        assert "argument 'gauge' of the binding function 'share' must be annotated AmountArc, since the place holds" in refusal(
            *nodes, Transition("Look", nothing, inputs=[arc], binding_function=BindingFunctions.function(share)),
        )
        assert "pairs it by key 'size', and an amount has no key" in refusal(*nodes, Transition(
            "Look", nothing, inputs=[arc, Arcs.take("order", "Orders")],
            guard=Guards.same_key(("order", "size"), ("gauge", "size")),
        ))


def test_no_number_of_tokens_follows_an_amount_that_is_read():
    for arc in (Arcs.read("gauge", "Vat", amount=1), Arcs.read("gauge", "Vat", amount="all"), Arcs.inhibit("gauge", "Vat", amount=1)):
        with pytest.raises(ValueError, match="input arc 'gauge' is of an amount at place 'Vat', not of tokens: a number of tokens"):
            Transition("Look", nothing, inputs=[arc], outputs=[Arcs.output("out", "Out", count=Arcs.as_many_as("gauge"))])


def test_on_a_batch_transition_and_on_a_port_of_a_net_inside_neither_is_built_yet():
    for arc in (Arcs.read("gauge", "Vat", amount=1), Arcs.read("gauge", "Vat", amount="all"), Arcs.inhibit("gauge", "Vat", amount=1)):
        with pytest.raises(ValueError, match="input arc 'gauge' declares an amount; an amount on a batch transition is not built yet"):
            Transition("Look", nothing, batch=True, inputs=[Arcs.take("slip", "Slips", list_of=1), arc])
    assert refusal(QuantitativePlace("Vat", "whole"), Place("Slips", str), Transition(
        "Look", nothing, batch=True, inputs=[Arcs.take("slip", "Slips", list_of=1), Arcs.inhibit("gauge", "Vat")],
    )) == "input arc 'gauge' of transition 'Look' on place 'Vat': an amount on a batch transition is not built yet"
    for arc in (Arcs.read("beer", Port("Cellar", "Keg"), amount=1), Arcs.read("beer", Port("Cellar", "Keg"), amount="all"),
                Arcs.inhibit("beer", Port("Cellar", "Keg"))):
        cellar = NetOperations.build([QuantitativePlace("Keg", "whole", 3, port=True)])
        assert refusal(SubnetPlace("Cellar", cellar), Transition("Serve", nothing, inputs=[arc])).endswith(
            "an arc of one net on an amount of a net inside it is not built yet"
        )


def test_the_constructors_say_what_they_take():
    assert inspect.signature(Arcs.read).parameters["amount"].default is None
    assert inspect.signature(Arcs.inhibit).parameters["amount"].default is None
    assert Arcs.inhibit("hold", "Holds").count == 1, "on a place of tokens an inhibitor arc's count is 1 unless declared"
