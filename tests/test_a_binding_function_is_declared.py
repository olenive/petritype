"""A transition's binding function is declared by keyword, made by
``BindingFunctions.function``, and every argument of it carries a type hint the
library reads when the net is built: ``Candidates[T]`` says the function decides
that arc. What it is handed, ``Candidates`` and ``Level``, are values it cannot
change (``petritype.core.binding_functions``)."""

import functools
import re
from typing import Annotated, Any, Optional

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs, BindingFunction, BindingFunctions, Candidates, Filters, Guards, Level, Net, NetOperations, Place, Transition,
)


def merge(a: list[int]) -> int:
    return len(a)


def share(a: Candidates[int], out: Level) -> Optional[dict[str, list[int]]]:
    return {"a": list(a)}


type Pots = Candidates[int]


def net_with(binding_function: BindingFunction, *, inputs: Optional[list] = None) -> Net:
    """``Merge`` takes all from ``A`` along ``a`` and puts one token in ``C``, along
    ``out``, with ``binding_function``."""
    return NetOperations.build([
        Place("A", int, [1, 2, 3]), Place("C", int),
        Transition(
            "Merge", merge, binding_function=binding_function,
            inputs=inputs if inputs is not None else [Arcs.take("a", "A", list_of="all")],
            outputs=[Arcs.output("out", "C")],
        ),
    ])


LEVEL = Level(amount=3, out=0, coming=1, minimum=0, capacity=5, available=3, room=1)


class TestMakingOne:
    def test_a_function_goes_by_its_own_name_and_asks_for_its_arguments_in_order(self):
        made = BindingFunctions.function(share)
        assert isinstance(made, BindingFunction)
        assert (made.function, made.call, made.asks) == ("share", share, ("a", "out"))

    def test_a_name_given_names_it(self):
        assert BindingFunctions.function(share, name="even").function == "even"

    def test_two_made_of_one_function_and_name_are_equal(self):
        assert BindingFunctions.function(share) == BindingFunctions.function(share)
        assert BindingFunctions.function(share) != BindingFunctions.function(share, name="other")

    def test_a_function_without_a_name_of_its_own_needs_one(self):
        with pytest.raises(ValueError, match="needs a name for a function without one of its own"):
            BindingFunctions.function(lambda a: None)

    def test_an_async_function_is_refused(self):
        async def later(a: Candidates[int]) -> None:
            return None

        with pytest.raises(TypeError, match="an async function cannot answer it"):
            BindingFunctions.function(later)

    @pytest.mark.parametrize("name", ["as_much_as_fits", "declaration_order", "even_shares"])
    def test_a_standard_binding_function_s_name_is_refused(self, name):
        with pytest.raises(ValueError, match=f"{name!r} is a standard binding function's name; a designer's binding "
                                             f"function is named otherwise"):
            BindingFunctions.function(share, name=name)

    def test_a_standard_binding_function_s_name_is_refused_however_it_is_built(self):
        with pytest.raises(ValidationError, match="'even_shares' is a standard binding function's name"):
            BindingFunction(function="even_shares", call=share)

    def test_a_standard_filter_s_name_is_refused(self):
        with pytest.raises(ValueError, match="'all_of' is a standard filter's or guard's name"):
            BindingFunctions.function(share, name="all_of")

    def test_one_that_asks_for_nothing_is_refused(self):
        def nothing() -> None:
            return None

        with pytest.raises(TypeError, match="the binding function 'nothing' asks for nothing, so it gives one answer "
                                            "always; .* It names each arc of all it decides, and what it reads"):
            BindingFunctions.function(nothing)

    def test_one_with_an_argument_that_cannot_be_given_by_name_is_refused(self):
        def gathered(*arcs: Any) -> None:
            return None

        with pytest.raises(TypeError, match="has the argument 'arcs', which cannot be given by name"):
            BindingFunctions.function(gathered)


class TestDeclaringOne:
    def test_a_transition_reads_its_binding_function_back(self):
        made = BindingFunctions.function(share)
        assert net_with(made).transition_named("Merge").binding_function is made  # type: ignore[union-attr]

    def test_a_transition_has_none_unless_declared(self):
        assert Transition("T", merge).binding_function is None

    def test_it_is_given_by_keyword_alone(self):
        made = BindingFunctions.function(share)
        with pytest.raises(TypeError, match="takes at most 6 positional arguments"):
            Transition("T", merge, None, None, 0.0, None, made)  # type: ignore[call-arg]

    def test_a_bare_function_is_refused_with_what_to_write(self):
        with pytest.raises(TypeError, match=r"the binding function of transition 'T' is a BindingFunction made "
                                                  r"by BindingFunctions, not a bare function: "
                                                  r"BindingFunctions.function\(f\)"):
            Transition("T", merge, binding_function=share)  # type: ignore[arg-type]

    def test_anything_else_is_refused(self):
        with pytest.raises(TypeError, match="is a BindingFunction made by BindingFunctions, not int"):
            Transition("T", merge, binding_function=3)  # type: ignore[arg-type]

    def test_a_copy_keeps_it(self):
        made = BindingFunctions.function(share)
        transition = Transition("T", merge, binding_function=made, inputs=[Arcs.take("a", "A", list_of="all")])
        assert transition.model_copy(update={"group": "G"}).binding_function is made


class TestItsTypeHints:
    def test_every_argument_carrying_a_hint_builds(self):
        net_with(BindingFunctions.function(share))

    def test_an_argument_without_a_hint_is_refused_when_the_net_is_built(self):
        def unhinted(a: Candidates[int], out) -> None:  # noqa: ANN001
            return None

        made = BindingFunctions.function(unhinted)
        with pytest.raises(ValueError, match="argument 'out' of the binding function 'unhinted' of transition 'Merge' "
                                             "carries no type hint; each argument of a binding function carries one, "
                                             "read when the net is built"):
            net_with(made)

    def test_a_lambda_s_arguments_carry_no_hint(self):
        made = BindingFunctions.function(lambda a: None, name="any_lambda")
        with pytest.raises(ValueError, match="argument 'a' of the binding function 'any_lambda' of transition 'Merge' "
                                             "carries no type hint"):
            net_with(made)

    @pytest.mark.parametrize("how", ["partial", "callable object"])
    def test_a_partial_or_a_callable_object_is_refused_whatever_hints_it_has(self, how):
        class Sharer:
            def __call__(self, a: Candidates[int]) -> None:
                return None

        call = functools.partial(share, out=LEVEL) if how == "partial" else Sharer()
        made = BindingFunctions.function(call, name="wrapped")
        with pytest.raises(ValueError, match="the binding function 'wrapped' of transition 'Merge' is a "
                                             "functools.partial or a callable object, whose arguments carry no type "
                                             "hint the library reads; .* Wrap it in a function defined with def"):
            net_with(made)

    def test_a_method_s_hints_are_read(self):
        class Sharer:
            def share(self, a: Candidates[int]) -> None:
                return None

        made = BindingFunctions.function(Sharer().share)
        assert made.asks == ("a",)
        net_with(made)
        assert BindingFunctions._decides(made, "") == frozenset({"a"})

    def test_hints_that_cannot_be_read_are_refused(self):
        def unreadable(a: "Nowhere") -> None:  # type: ignore[name-defined]  # noqa: F821
            return None

        made = BindingFunctions.function(unreadable)
        with pytest.raises(ValueError, match="the type hints of the binding function 'unreadable' of transition "
                                             "'Merge' cannot be read: NameError: .*'Nowhere'"):
            net_with(made)

    def test_hints_are_read_when_the_net_is_built_not_when_the_function_is_made(self):
        namespace: dict[str, Any] = {"Candidates": Candidates}
        exec("def later(a: 'Later') -> None:\n    return None", namespace)
        made = BindingFunctions.function(namespace["later"])
        namespace["Later"] = Candidates[int]
        net_with(made)
        assert BindingFunctions._decides(made, "") == frozenset({"a"})

    def test_a_function_wrapped_with_functools_wraps_is_read_through(self):
        @functools.wraps(share)
        def recorded(*handed: Any, **named: Any) -> Any:
            return share(*handed, **named)

        made = BindingFunctions.function(recorded)
        assert made.asks == ("a", "out")
        net_with(made)
        assert BindingFunctions._decides(made, "") == frozenset({"a"})


class TestCandidatesAsked:
    @pytest.mark.parametrize("hint", [
        Candidates[int], Candidates, Annotated[Candidates[int], "decided"], Pots, Candidates[list[int]],
    ])
    def test_these_ask_for_candidates(self, hint):
        assert BindingFunctions._asks_for_candidates(hint)

    @pytest.mark.parametrize("hint", [int, list[int], Level, Optional[Candidates[int]], Any, list[Candidates[int]]])
    def test_these_do_not(self, hint):
        assert not BindingFunctions._asks_for_candidates(hint)

    def test_the_arcs_it_decides_are_its_arguments_annotated_candidates(self):
        def reads(a: Pots, b: Annotated[Candidates[int], "x"], c: list[int], out: Level, limit: int) -> None:
            return None

        made = BindingFunctions.function(reads)
        assert BindingFunctions._decides(made, "") == frozenset({"a", "b"})


class TestCandidates:
    def test_it_is_a_sequence_of_the_tokens_oldest_first_with_its_place_s_level(self):
        handed = Candidates([3, 1, 2], LEVEL)
        assert (list(handed), len(handed), handed[0], handed[-1], list(handed[1:])) == ([3, 1, 2], 3, 3, 2, [1, 2])
        assert handed.level is LEVEL
        assert 1 in handed and handed.index(2) == 2 and handed.count(3) == 1
        assert list(reversed(handed)) == [2, 1, 3]

    def test_it_hands_the_tokens_themselves(self):
        token = object()
        assert Candidates([token], LEVEL)[0] is token

    def test_it_cannot_be_changed(self):
        handed: Any = Candidates([1, 2], LEVEL)
        for change in (lambda: handed.append(3), lambda: handed.__setitem__(0, 9), lambda: handed.clear()):
            with pytest.raises((AttributeError, TypeError)):
                change()
        with pytest.raises(AttributeError):
            handed.level = LEVEL
        assert list(handed) == [1, 2]

    def test_it_equals_another_of_the_same_tokens_and_level(self):
        assert Candidates([1, 2], LEVEL) == Candidates((1, 2), LEVEL)
        assert Candidates([1, 2], LEVEL) != Candidates([2, 1], LEVEL)
        assert Candidates([1], LEVEL) != Candidates([1], LEVEL.model_copy(update={"room": 0}))
        assert Candidates([1], LEVEL) != [1]
        assert repr(Candidates([1], LEVEL)).startswith("Candidates([1], level=Level(amount=3")


class TestLevel:
    def test_it_holds_ten_figures_in_numbers_of_one_kind(self):
        assert LEVEL.model_dump() == {
            "amount": 3, "out": 0, "coming": 1, "minimum": 0, "capacity": 5, "available": 3, "room": 1,
            "reading": None, "absolute_tolerance": None, "relative_tolerance": None,
        }
        unlimited = Level(amount=2, out=1, coming=0, minimum=0, capacity=None, available=2, room=None)
        assert (unlimited.capacity, unlimited.room) == (None, None)

    def test_it_cannot_be_changed(self):
        with pytest.raises(ValidationError):
            LEVEL.amount = 4  # type: ignore[misc]

    @pytest.mark.parametrize("figures", [
        {"amount": -1}, {"room": -1}, {"amount": 1.5}, {"amount": True}, {"capacity": "5"},
    ])
    def test_it_holds_no_figure_that_contradicts_the_others_and_nothing_of_another_kind(self, figures):
        with pytest.raises(ValidationError):
            Level(**{**LEVEL.model_dump(), **figures})

    @pytest.mark.parametrize(("figures", "words"), [
        ({"minimum": 6, "available": 0}, "a level of capacity 5 and minimum 6: no minimum is above the capacity"),
        ({"minimum": 6},
         "a level of capacity 5 and minimum 6: no minimum is above the capacity; also, a level of 3 present and minimum "
         "6 has 0 available, what is present above its minimum, not 3"),
        ({"amount": 4, "out": 2},
         "a level of 4 present and 2 out is over its capacity of 5: a place holds both within it; also, a level of 4 "
         "present and minimum 0 has 4 available, what is present above its minimum, not 3; also, a level has a room of "
         "0, its capacity less what is present, out and coming, not 1"),
        ({"capacity": None, "room": None},
         "a level without a capacity has 1 coming: room is reserved under a capacity alone"),
        ({"capacity": None},
         "a level without a capacity has 1 coming: room is reserved under a capacity alone; also, a level without a "
         "capacity has a room of 1: room is under a capacity alone"),
        ({"available": 2},
         "a level of 3 present and minimum 0 has 3 available, what is present above its minimum, not 2"),
        ({"minimum": 4, "available": 1},
         "a level of 3 present and minimum 4 has 0 available, what is present above its minimum, not 1"),
        ({"room": 2}, "a level has a room of 1, its capacity less what is present, out and coming, not 2"),
        ({"coming": 4, "room": 1}, "a level has a room of 0, its capacity less what is present, out and coming, not 1"),
        ({"capacity": None, "coming": 0},
         "a level without a capacity has a room of 1: room is under a capacity alone"),
    ])
    def test_figures_that_contradict_each_other_are_refused_naming_each_contradiction(self, figures, words):
        with pytest.raises(ValidationError) as refused:
            Level(**{**LEVEL.model_dump(), **figures})
        [error] = refused.value.errors()
        assert error["msg"] == f"Value error, {words}"

    def test_a_level_a_place_could_have_is_taken(self):
        """More coming than there is room for, as an output arc's most may be, leaves a
        room of 0; less present than the minimum, nothing available."""
        for figures in (
            {"coming": 4, "room": 0}, {"minimum": 4, "available": 0}, {"amount": 5, "coming": 0, "available": 5, "room": 0},
            {"out": 1, "room": 0}, {"capacity": None, "coming": 0, "room": None}, {"minimum": 5, "available": 0},
        ):
            Level(**{**LEVEL.model_dump(), **figures})


class TestOneNameOneFunction:
    """Within one net one name stands for one function among its filters, guards,
    priorities, selector, timings, deadlines, waits between tries, placement functions
    and binding functions (``rules/nets-and-tokens.md`` 15)."""

    @staticmethod
    def made(least: int) -> Any:
        def share(a: Candidates[int]) -> Optional[dict[str, list[int]]]:
            return {"a": list(a)} if len(a) >= least else None
        return share

    def two(self, first: BindingFunction, second: BindingFunction, **more: Any) -> Net:
        return NetOperations.build([
            Place("A", int, [1, 2, 3]), Place("B", int, [4]), Place("C", int),
            Transition("Merge", merge, binding_function=first, inputs=[Arcs.take("a", "A", list_of="all")],
                       outputs=[Arcs.output("out", "C")]),
            Transition("Other", merge, binding_function=second, inputs=[Arcs.take("a", "B", list_of="all")],
                       outputs=[Arcs.output("out", "C")], **more),
        ])

    def test_two_binding_functions_by_one_name_that_are_two_functions_are_refused(self):
        with pytest.raises(ValueError, match=re.escape(
            "the binding function of transition 'Other' is named 'share', as a function of the binding function of "
            "transition 'Merge' is, but is another function; a name names one function in a net, among its filters, "
            "guards, priorities, selector, timings, deadlines, waits between tries, placement functions and binding "
            "functions: name the two apart"
        )):
            self.two(BindingFunctions.function(self.made(1)), BindingFunctions.function(self.made(2)))

    def test_one_function_on_two_transitions_is_one_name(self):
        same = BindingFunctions.function(self.made(1))
        self.two(same, same)
        self.two(BindingFunctions.function(share), BindingFunctions.function(share))

    def test_a_guard_named_as_a_binding_function_is_refused(self):
        def share(a: list[int]) -> bool:
            return True

        with pytest.raises(ValueError, match=re.escape(
            "the guard of transition 'Other' is named 'share', as a function of the binding function of transition "
            "'Merge' is, but is another function"
        )):
            same = BindingFunctions.function(self.made(1))
            self.two(same, same, guard=Guards.function(share))

    def test_a_filter_named_as_a_binding_function_is_refused(self):
        with pytest.raises(ValueError, match=re.escape(
            "input arc 'a' of transition 'Merge' has a filter named 'share', as a function of the binding function of "
            "transition 'Merge' is, but is another function"
        )):
            NetOperations.build([
                Place("A", int, [1, 2, 3]), Place("C", int),
                Transition("Merge", merge, binding_function=BindingFunctions.function(share),
                           inputs=[Arcs.take("a", "A", list_of="all", filter=Filters.function(bool, name="share"))],
                           outputs=[Arcs.output("out", "C")]),
            ])
