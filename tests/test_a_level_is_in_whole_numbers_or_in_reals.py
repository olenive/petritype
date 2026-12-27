"""``Level[int]`` is a level in whole numbers, and plain ``Level`` is the same; ``Level[float]``
is one in reals. A level made by hand has figures of the kind its type names, the library
hands each place's level as its kind, and a binding function that asks for a level of the
other kind is refused when its net is built."""

import asyncio
import copy
import pickle
import re
from typing import Annotated, Any, Optional, TypeVar

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs, BindingFunctions, Candidates, Level, NestedNets, NetOperations, Place, Port, QuantitativePlace,
    SubnetPlace, Transition,
)

SHELF = {
    "amount": 3, "out": 0, "coming": 1, "minimum": 0, "capacity": 5, "available": 3, "room": 1, "reading": None,
    "absolute_tolerance": None, "relative_tolerance": None,
}
KEG = {name: None if figure is None else float(figure) for name, figure in SHELF.items()}
KEG.update(absolute_tolerance=0.0, relative_tolerance=1e-9)

type Reals = Level[float]
Some = TypeVar("Some")


def refusal(kind: Any, figures: dict[str, Any]) -> str:
    with pytest.raises(ValidationError) as refused:
        kind(**figures)
    [error] = refused.value.errors()
    return error["msg"].removeprefix("Value error, ")


class TestALevelMadeByHand:
    def test_plain_level_is_a_level_in_whole_numbers(self):
        assert Level[int] is Level
        assert repr(Level[int](**SHELF)).startswith("Level(amount=3, ")

    def test_a_level_in_reals_is_a_level_and_shows_its_kind(self):
        level = Level[float](**KEG)
        assert isinstance(level, Level) and type(level) is Level[float] is not Level
        assert level.model_dump() == KEG
        assert repr(level).startswith("Level[float](amount=3.0, ")

    def test_whole_numbers_are_no_level_in_reals(self):
        assert refusal(Level[float], SHELF) == (
            "a Level[float] says that what is present is 3: its figures are all reals, each a float; a level in whole "
            "numbers is a Level[int]"
        )

    @pytest.mark.parametrize("kind", [Level, Level[int]])
    def test_reals_are_no_level_in_whole_numbers_nor_a_plain_level(self, kind):
        assert refusal(kind, KEG) == (
            "a Level[int], as a plain Level is, says that what is present is 3.0: its figures are all whole numbers, "
            "each an int; a level in reals is a Level[float]"
        )

    @pytest.mark.parametrize("kind, figures, words", [
        (Level[float], {**KEG, "capacity": 5}, "a level of 3.0 present says that the capacity is 5"),
        (Level[int], {**SHELF, "capacity": 5.0}, "a level of 3 present says that the capacity is 5.0"),
        (Level, {**SHELF, "room": 1.0}, "a level of 3 present says that the room is 1.0"),
    ])
    def test_one_figure_of_the_other_kind_is_named(self, kind, figures, words):
        assert refusal(kind, figures).startswith(f"{words}: its figures are of one kind")

    def test_a_level_in_reals_is_copied_and_pickled_as_one(self):
        level = Level[float](**KEG)
        for made in (copy.copy(level), copy.deepcopy(level), pickle.loads(pickle.dumps(level))):
            assert made == level and type(made) is Level[float]

    @pytest.mark.parametrize("other", [str, bool, complex])
    def test_a_level_of_anything_else_is_refused(self, other):
        with pytest.raises(TypeError, match=re.escape(f"there is no Level[{other.__name__}]: a level is in whole")):
            Level[other]

    def test_a_helper_for_levels_of_either_kind_may_be_annotated(self):
        for hint in (Level[int | float], Level[Any], Level[Some]):
            assert issubclass(hint, Level)


def test_the_level_of_a_quantitative_place_is_of_its_kind():
    cellar = NetOperations.build([QuantitativePlace("Keg", "real", 1.5, port=True)])
    net = NetOperations.build([QuantitativePlace("Till", "whole", 20), SubnetPlace("Cellar", cellar)])
    assert type(NestedNets.level(net, "Till")) is Level
    assert type(NestedNets.level(net, Port("Cellar", "Keg"))) is Level[float]


def handed_as(hint: Any) -> Any:
    """What the binding function of ``Merge`` is handed for its output arc ``out`` into
    ``C``, a place of tokens, where it asks for it as ``hint``."""
    def merge(a: list[int]) -> int:
        return len(a)

    def share(a, out):
        handed.append(out)
        return {"a": list(a)}

    handed: list[Any] = []
    share.__annotations__ = {"a": Candidates[int], "out": hint}
    net = NetOperations.build([
        Place("A", int, [1, 2]), Place("C", int, capacity=5),
        Transition("Merge", merge, binding_function=BindingFunctions.function(share),
                   inputs=[Arcs.take("a", "A", list_of="all")], outputs=[Arcs.output("out", "C")]),
    ])
    asyncio.run(NetOperations.fire(net))
    return handed[0]


class TestALevelABindingFunctionAsksFor:
    @pytest.mark.parametrize("hint", [Level, Level[int], Annotated[Level[int], "the shelf"], Level[int | float]])
    def test_a_place_of_tokens_hands_its_level_in_whole_numbers(self, hint):
        assert type(handed_as(hint)) is Level

    @pytest.mark.parametrize("hint", [Level[float], Annotated[Level[float], "the keg"], Reals, "Level[float]"])
    def test_a_level_in_reals_of_a_place_of_tokens_is_refused(self, hint):
        with pytest.raises(ValueError, match=re.escape(
            "the binding function 'share' of transition 'Merge' asks for 'out', output arc 'out' into place 'C', as "
            "Level[float]; a place of tokens has a level in whole numbers: annotate it Level"
        )):
            handed_as(hint)

    @pytest.mark.parametrize("hint, kind", [
        (Level, "whole"), (Level[int], "whole"), (Level[float], "real"), (Reals, "real"),
        (Annotated[Level[float], "x"], "real"), (Level[int | float], None), (int, None), (Candidates[int], None),
        (Optional[Level[float]], None), (Any, None),
    ])
    def test_the_kind_of_level_an_annotation_asks_for(self, hint, kind):
        assert BindingFunctions._level_kind(hint) == kind
