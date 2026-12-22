"""What a binding function may ask for, checked when its net is built: each of its
arguments names an input arc, an output arc or a net parameter; it decides each
input arc of all it names, asked for as ``Candidates``, and no other arc; an arc it
decides has no filter over all and no reach entry following it; and a batch
transition has none. Each refusal names the transition, the function and the
argument, and says why."""

import re
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Level, Net, NetOperations, Place, Transition,
)


def take(a: list[Any] = [], b: Any = None, c: Any = None, s: list[Any] = [], **more: Any) -> Any:  # noqa: B006
    return 0


def take_two(a: list[Any], b: list[Any]) -> Any:
    return 0


def net_of(call: Callable[..., Any], *, inputs: Optional[list] = None, outputs: Optional[list] = None,
           params: Optional[dict] = None, **more: Any) -> Net:
    """``T`` takes all from ``A`` along ``a``, one from ``B`` along ``b``, reads one from
    ``C`` along ``c``, surveys ``S`` along ``s`` and is inhibited by ``I``; it puts one
    token in ``Out`` along ``out``. ``call`` is its binding function."""
    return NetOperations.build([
        Place("A", int, [1, 2]), Place("B", int, [3]), Place("C", int, [4]), Place("S", int, [5]),
        Place("I", int), Place("Out", int),
        Transition(
            "T", more.get("function", take), {"k": 1} if "k" in more else None,
            binding_function=BindingFunctions.function(call),
            inputs=inputs if inputs is not None else [
                Arcs.take("a", "A", list_of="all"), Arcs.take("b", "B"), Arcs.read("c", "C"),
                Arcs.read("s", "S", list_of="all"), Arcs.inhibit("i", "I"),
            ],
            outputs=outputs if outputs is not None else [Arcs.output("out", "Out")],
        ),
    ], params=params)


def refused(words: str) -> Any:
    return pytest.raises(ValueError, match=re.escape(words))


class TestWhatItMayAskFor:
    def test_an_arc_it_decides_the_arcs_the_engine_picks_an_output_arc_and_a_parameter(self):
        def every(a: Candidates[int], b: int, c: int, s: list[int], out: Level, limit: int) -> None:
            return None

        net = net_of(every, params={"limit": 2})
        assert BindingFunctions._decides(net.transitions[0].binding_function, "") == {"a"}  # type: ignore[arg-type]

    def test_an_input_and_an_output_arc_of_one_name_into_one_place(self):
        def same(a: Candidates[int]) -> None:
            return None

        net_of(same, outputs=[Arcs.output("out", "Out"), Arcs.output("a", "A", passes_on="a")])

    def test_a_survey_on_a_place_no_arc_of_all_takes_from(self):
        def survey(a: Candidates[int], s: list[int]) -> None:
            return None

        net_of(survey)

    def test_an_arc_of_all_it_does_not_name_is_left_to_the_default(self):
        def none_of_all(b: int) -> None:
            return None

        net_of(none_of_all)


class TestWhatItIsRefused:
    def test_an_argument_that_names_nothing(self):
        def stray(a: Candidates[int], missing: int) -> None:
            return None

        with refused("the binding function 'stray' of transition 'T' asks for 'missing', which is neither an arc of "
                     "the transition nor a parameter of the net"):
            net_of(stray)

    def test_a_constant_of_the_transition_is_not_handed_to_it(self):
        def constant(a: Candidates[int], k: int) -> None:
            return None

        with refused("asks for 'k', which is neither an arc of the transition nor a parameter of the net; a keyword "
                     "the transition fixes for its transition function is not handed to a binding function"):
            net_of(constant, k=1)

    def test_a_name_both_an_input_arc_and_an_output_arc_into_another_place(self):
        def both(a: Candidates[int]) -> None:
            return None

        with refused("the binding function 'both' of transition 'T' asks for 'a', which names both input arc 'a', "
                     "from place 'A', and output arc 'a', into place 'Out', so it could be handed either: name the two "
                     "arcs apart"):
            net_of(both, outputs=[Arcs.output("a", "Out")])

    def test_a_name_both_an_output_arc_and_a_parameter(self):
        def both(a: Candidates[int], out: Level) -> None:
            return None

        with refused("the binding function 'both' of transition 'T' asks for 'out', which names both output arc "
                     "'out', into place 'Out', and a parameter of the net, so it could be handed either: name the arc "
                     "or the parameter otherwise"):
            net_of(both, params={"out": 1})

    @pytest.mark.parametrize("hint", ["Candidates[int]", "int"])
    def test_an_inhibitor_arc(self, hint):
        namespace: dict[str, Any] = {"Candidates": Candidates}
        exec(f"def inhibitor(a: Candidates[int], i: {hint}) -> None:\n    return None", namespace)
        candidates = " as Candidates" if hint.startswith("Candidates") else ""
        with refused(f"the binding function 'inhibitor' of transition 'T' asks for 'i'{candidates}, an inhibitor "
                     f"arc, which hands nothing"):
            net_of(namespace["inhibitor"])

    def test_candidates_on_a_read_arc(self):
        def read(a: Candidates[int], c: Candidates[int]) -> None:
            return None

        with refused("the binding function 'read' of transition 'T' asks for 'c' as Candidates, but it is a read arc, "
                     "which reads the tokens the engine picks: a binding function decides only arcs that take all. "
                     "Annotate it with the arc's own type"):
            net_of(read)

    def test_candidates_on_a_survey_arc(self):
        def survey(a: Candidates[int], s: Candidates[int]) -> None:
            return None

        with refused("asks for 's' as Candidates, but it is a survey arc, which reads what the firing's takes leave: "
                     "a binding function decides only arcs that take all"):
            net_of(survey)

    @pytest.mark.parametrize("list_of, form", [(None, "T"), (2, "list[T]")])
    def test_candidates_on_an_arc_of_a_number_for_now(self, list_of, form):
        def fixed(a: Candidates[int], b: Candidates[int]) -> None:
            return None

        weight = 1 if list_of is None else list_of
        with refused(f"the binding function 'fixed' of transition 'T' asks for 'b' as Candidates, but input arc 'b' "
                     f"takes {weight}: a binding function does not yet choose the tokens of an arc that takes a number, "
                     f"which the engine picks. Annotate it as a guard's argument for the arc, {form} for the place's T"):
            net_of(fixed, inputs=[Arcs.take("a", "A", list_of="all"), Arcs.take("b", "B", list_of=list_of)],
                   function=take if list_of is None else take_two)

    def test_candidates_on_an_output_arc(self):
        def output(a: Candidates[int], out: Candidates[int]) -> None:
            return None

        with refused("asks for 'out', output arc 'out' into place 'Out', as Candidates; an output arc hands the Level "
                     "of its place, and only an input arc that takes all is handed candidates"):
            net_of(output)

    def test_candidates_on_a_parameter(self):
        def parameter(a: Candidates[int], limit: Candidates[int]) -> None:
            return None

        with refused("asks for 'limit', a parameter of the net, as Candidates; only an input arc that takes all is "
                     "handed candidates: annotate it with the parameter's type"):
            net_of(parameter, params={"limit": 2})

    @pytest.mark.parametrize("hint", ["list[int]", "Level"])
    def test_an_arc_of_all_asked_for_other_than_as_candidates(self, hint):
        namespace: dict[str, Any] = {"Level": Level}
        exec(f"def otherwise(a: {hint}) -> None:\n    return None", namespace)
        with refused("the binding function 'otherwise' of transition 'T' asks for 'a', input arc 'a', which takes all, "
                     "as other than Candidates; a binding function decides each arc of all it names, handed its "
                     "candidates, since what the arc would take otherwise depends on the function's own answer: "
                     "annotate it Candidates[T]"):
            net_of(namespace["otherwise"])

    def test_a_filter_over_all_on_an_arc_it_decides(self):
        def decides(a: Candidates[int]) -> None:
            return None

        def first(tokens: list[int]) -> list[int]:
            return tokens[:1]

        with refused("input arc 'a' of transition 'T' has the filter over all 'first', and the binding function "
                     "'decides' of transition 'T' decides it; only one of them chooses the arc's tokens: give the arc "
                     "a filter of one token, or leave the choice to the binding function"):
            net_of(decides, inputs=[Arcs.take("a", "A", list_of="all", filter=Filters.over_all(first))])

    def test_a_filter_of_one_token_on_an_arc_it_decides(self):
        def decides(a: Candidates[int]) -> None:
            return None

        net_of(decides, inputs=[Arcs.take("a", "A", list_of="all", filter=Filters.function(bool, name="nonzero"))])

    def test_a_survey_it_reads_on_a_place_where_an_arc_of_all_takes(self):
        def survey(a: Candidates[int], s: list[int]) -> None:
            return None

        with refused("the binding function 'survey' of transition 'T' asks for 's', a survey arc on place 'A', where "
                     "input arc 'a' takes all: the survey reads what the firing's takes leave, and so what the "
                     "function's own answer leaves, which it cannot be handed before it answers"):
            net_of(survey, inputs=[Arcs.take("a", "A", list_of="all"), Arcs.read("s", "A", list_of="all")])

    def test_a_survey_it_reads_where_an_arc_of_all_left_to_the_default_takes(self):
        def survey(b: int, s: list[int]) -> None:
            return None

        with refused("asks for 's', a survey arc on place 'A', where input arc 'a' takes all"):
            net_of(survey, inputs=[
                Arcs.take("a", "A", list_of="all"), Arcs.take("b", "B"), Arcs.read("s", "A", list_of="all"),
            ])


class Unit:
    """A token that carries a net, as a reach needs."""

    def __init__(self) -> None:
        self.net = NetOperations.build([Place("Box", int, capacity=5)], exposed=True)

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"net": self.net}


def test_an_arc_of_all_whose_number_a_reach_entry_follows():
    def decides(parts: Candidates[int]) -> None:
        return None

    def build(parts: list[int], unit: Unit) -> Any:
        return unit

    with refused("the binding function 'decides' of transition 'Fill' decides input arc 'parts', whose number the "
                 "reach of 'Box' on input arc 'unit' follows; a binding function decides no arc of all whose number a "
                 "reach entry follows, since it is handed no level in a carried net"):
        NetOperations.build([
            Place("Parts", int, [1, 2]), Place("Units", Unit, [Unit()], nested=True), Place("Done", Unit),
            Transition(
                "Fill", build, binding_function=BindingFunctions.function(decides),
                inputs=[
                    Arcs.take("parts", "Parts", list_of="all"),
                    Arcs.take("unit", "Units", reaches=[Arcs.reach("Box", count=Arcs.as_many_as("parts"))]),
                ],
                outputs=[Arcs.output("done", "Done", passes_on="unit")],
            ),
        ])


def test_a_batch_transition_declares_none():
    def batch(b: list[int]) -> None:
        return None

    def each(b: list[int]) -> list[int]:
        return b

    with refused("transition 'T' fires in batches and declares the binding function 'batch'; a batch transition "
                 "declares none: each time of a batch firing takes a number of tokens, and no arc of it takes all"):
        Transition("T", each, batch=True, binding_function=BindingFunctions.function(batch),
                   inputs=[Arcs.take("b", "B", list_of=1)], outputs=[Arcs.output("out", "Out")])
