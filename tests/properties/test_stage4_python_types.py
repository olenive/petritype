"""Stage 4 property tests: Python type rules, output routing, isolation, and PassOn.

Covers ``rules/in-python.md`` 1-19:
- Strict value/type checking (``bool``/``int``/``float`` separation, subclasses,
  ``Annotated``, PEP 695 type aliases, ``Optional``, ``Literal``, ``Any``,
  ``Results``, Pydantic models vs dicts, and build-time refusal of uncheckable types).
- Agreement between build-time annotation checks and run-time landing checks
  across ``(place_type, arc_decl, return_annotation, value)`` combinations,
  including places of lists, ``None``, ``[]``, ``[None]``, ``PassOn``,
  ``Results``, unions, by-type ambiguity, and batch outputs.
- Mutation isolation for non-frozen tokens vs ``Shared`` identity preservation
  and multi-arc duplication.
- ``PassOn`` acceptance of unchanged copies and refusal of mutated copies,
  classes lacking ``__eq__``, and non-taken tokens.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, NewType, Optional, Protocol, TypedDict, Union

import pytest
from hypothesis import given, strategies as st
from pydantic import BaseModel

from petritype import (
    Arcs,
    NetOperations,
    PassOn,
    Place,
    Results,
    Shared,
    Transition,
)
from petritype.core.type_comparisons import CompareTypes

pytestmark = pytest.mark.property


# --- Token and type fixtures -------------------------------------------------------------------


type IntAlias = int
type OptIntAlias = Optional[int]
type RowAlias = list[int]
type OptRowAlias = Optional[list[int]]
type BoxAlias[T] = list[T]

UserId = NewType("UserId", int)


class UserDict(TypedDict):
    id: int


class UncheckableProto(Protocol):
    def run(self) -> int: ...


class Animal:
    def __init__(self, name: str) -> None:
        self.name = name

    def __eq__(self, other: object) -> bool:
        return type(self) is type(other) and isinstance(other, Animal) and self.name == other.name


class Dog(Animal):
    pass


@dataclass(frozen=True)
class FrozenBox:
    value: int
    tags: tuple[str, ...]


@dataclass
class MutableBox:
    value: int
    items: list[int]


class FrozenModel(BaseModel, frozen=True):
    value: int
    label: str


class MutableModel(BaseModel):
    value: int
    items: list[int]


@dataclass
class SharedHolder:
    label: str
    local_items: list[int]
    shared_items: Shared[list[int]]


class PlainNoEq:
    """Mutable class with only ``object.__eq__``: cannot be passed on (in-python.md 15)."""

    def __init__(self, value: int) -> None:
        self.value = value


# --- 1. Strict runtime type checking (in-python.md 16-17) --------------------------------------


@given(
    b=st.booleans(),
    i=st.integers(min_value=-100, max_value=100),
    f=st.floats(min_value=-100.0, max_value=100.0, allow_nan=False, allow_infinity=False),
    s=st.text(max_size=5),
)
def test_strict_bool_int_float_and_results_separation(b: bool, i: int, f: float, s: str) -> None:
    # bool is not int; int is not float; float is not int; union accepts both
    assert CompareTypes.between_value_and_type(b, bool)
    assert not CompareTypes.between_value_and_type(b, int)
    assert not CompareTypes.between_value_and_type(b, float)

    assert CompareTypes.between_value_and_type(i, int)
    assert not CompareTypes.between_value_and_type(i, bool)
    assert not CompareTypes.between_value_and_type(i, float)

    assert CompareTypes.between_value_and_type(f, float)
    assert not CompareTypes.between_value_and_type(f, int)
    assert not CompareTypes.between_value_and_type(f, bool)

    assert CompareTypes.between_value_and_type(i, int | float)
    assert CompareTypes.between_value_and_type(f, int | float)
    assert not CompareTypes.between_value_and_type(b, int | float)

    # Annotated and PEP 695 aliases agree with unwrapped types
    assert CompareTypes.between_value_and_type(i, Annotated[int, "meta"])
    assert not CompareTypes.between_value_and_type(b, Annotated[int, "meta"])
    assert CompareTypes.between_value_and_type(i, IntAlias)
    assert not CompareTypes.between_value_and_type(b, IntAlias)
    assert CompareTypes.between_value_and_type(None, OptIntAlias)
    assert CompareTypes.between_value_and_type(i, OptIntAlias)
    assert not CompareTypes.between_value_and_type(f, OptIntAlias)

    # Subclass fits base class, never reverse
    assert CompareTypes.between_value_and_type(Dog(s), Animal)
    assert not CompareTypes.between_value_and_type(Animal(s), Dog)

    # Dict is never coerced to a Pydantic model
    assert not CompareTypes.between_value_and_type({"value": i, "label": s}, FrozenModel)
    assert CompareTypes.between_value_and_type(FrozenModel(value=i, label=s), FrozenModel)

    # Results fits NO type, Any included (in-python.md 6)
    res = Results(out=i)
    for target in (Any, object, int, Optional[int], Results):
        assert not CompareTypes.between_value_and_type(res, target)


@given(
    place_spec=st.sampled_from(
        [
            (type(None), True),
            (Optional[int], True),
            (int | None, True),
            (OptIntAlias, True),
            (Annotated[Optional[int], "m"], True),
            (Literal[None, 1], True),
            (Any, True),
            (object, True),
            (Optional[list[int]], True),
            (OptRowAlias, True),
            (int, False),
            (IntAlias, False),
            (Annotated[int, "m"], False),
            (list[int], False),
            (RowAlias, False),
            (Literal[1, 2], False),
            (int | str, False),
        ]
    )
)
def test_none_admission_rules_at_place_seeding(place_spec: tuple[Any, bool]) -> None:
    place_type, admits_none = place_spec
    if admits_none:
        net = NetOperations.build([Place("P", place_type, [None])])
        assert list(net.place("P").tokens) == [None]
    else:
        with pytest.raises((TypeError, ValueError)):
            NetOperations.build([Place("P", place_type, [None])])


@given(
    uncheckable=st.sampled_from(
        [
            UserId,
            list[UserId],
            Optional[UserId],
            UserDict,
            dict[str, UserDict],
            UncheckableProto,
            BoxAlias,
            BoxAlias[int],
        ]
    )
)
def test_uncheckable_place_types_refused_at_build(uncheckable: Any) -> None:
    with pytest.raises((TypeError, ValueError)):
        NetOperations.build([Place("P", uncheckable, [])])


# --- 2. Build-time vs run-time output arc & annotation agreement (in-python.md 7-13, 18) -------


def _make_annotated_function(return_ann: Any, has_return_ann: bool, value_fn: Any, input_ann: Any) -> Any:
    def function(x: Any) -> Any:
        return value_fn(x)

    anns: dict[str, Any] = {"x": input_ann}
    if has_return_ann:
        anns["return"] = return_ann
    function.__annotations__ = anns
    return function


# Parameterized place families covering scalars, Optional, Annotated, aliases, lists, Any, and subclasses.
OUTPUT_SCENARIOS = [
    # (place_type, is_list_place, admits_none, seed_val, good_val, bad_val, elem_ann, list_ann)
    (int, False, False, 1, 2, True, int, list[int]),
    (Annotated[int, "m"], False, False, 1, 2, 1.5, Annotated[int, "m"], list[int]),
    (IntAlias, False, False, 1, 2, "x", IntAlias, list[int]),
    (Optional[int], False, True, 1, None, "x", Optional[int], list[Optional[int]]),
    (OptIntAlias, False, True, 1, None, True, OptIntAlias, list[Optional[int]]),
    (list[int], True, False, [1], [], [True], list[int], list[list[int]]),
    (RowAlias, True, False, [1], [], ["a"], RowAlias, list[RowAlias]),
    (Annotated[list[int], "r"], True, False, [1], [], [1.0], list[int], list[list[int]]),
    (Optional[list[int]], True, True, [1], None, "x", Optional[list[int]], list[Optional[list[int]]]),
    (OptRowAlias, True, True, [1], None, 5, OptRowAlias, list[OptRowAlias]),
    (Any, False, True, 1, "anything", Results(a=1), Any, list[Any]),
]

ARC_DECLS = [
    ("one", {}),
    ("exact_2", {"count": 2}),
    ("zero_or_one", {"at_least": 0, "at_most": 1}),
    ("zero_to_two", {"at_least": 0, "at_most": 2}),
    ("one_to_any", {"at_least": 1, "at_most": "any"}),
]


@given(
    scenario=st.sampled_from(OUTPUT_SCENARIOS),
    arc_spec=st.sampled_from(ARC_DECLS),
    use_results=st.booleans(),
)
def test_build_and_landing_agree_on_output_shapes(
    scenario: tuple[Any, ...],
    arc_spec: tuple[str, dict[str, Any]],
    use_results: bool,
) -> None:
    place_type, is_list_place, admits_none, seed_val, good_val, bad_val, elem_ann, list_ann = scenario
    arc_kind, arc_kw = arc_spec
    single_or_opt = arc_kind in ("one", "zero_or_one")

    # Build a valid return annotation & runtime return value matching rules in in-python.md 7-13, 18
    if use_results:
        ret_ann: Any = Results
    elif arc_kind == "one":
        ret_ann = elem_ann
    elif arc_kind == "zero_or_one":
        ret_ann = Optional[elem_ann] if not admits_none else elem_ann
    else:
        ret_ann = list_ann

    # Choose a valid runtime value matching (arc_kind, is_list_place, admits_none)
    if arc_kind == "one":
        valid_ret: Any = good_val
        expected_landed = [good_val]
    elif arc_kind == "zero_or_one":
        # Returning None along 0..1 means NO token (even when place admits None! in-python.md 11)
        valid_ret = None
        expected_landed = []
    elif arc_kind == "exact_2":
        valid_ret = [seed_val, good_val]
        expected_landed = [seed_val, good_val]
    elif arc_kind == "zero_to_two":
        valid_ret = []
        expected_landed = []
    else:  # one_to_any
        valid_ret = [seed_val]
        expected_landed = [seed_val]

    def make_val(_x: Any) -> Any:
        return Results(out=valid_ret) if use_results else valid_ret

    function = _make_annotated_function(ret_ann, True, make_val, Any)
    net = NetOperations.build(
        [
            Place("In", Any, [seed_val]),
            Place("Out", place_type),
            Transition(
                "T",
                function,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out", **arc_kw)],
                inline=True,
            ),
        ]
    )
    firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert list(net.place("Out").tokens) == expected_landed

    # Now check bad value at runtime (via Results so build allows it): must fail as it lands!
    bad_ret = bad_val if single_or_opt else [bad_val, bad_val]
    bad_function = _make_annotated_function(Results, True, lambda _x: Results(out=bad_ret), Any)
    bad_net = NetOperations.build(
        [
            Place("In", Any, [seed_val]),
            Place("Out", place_type),
            Transition(
                "T",
                bad_function,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out", **arc_kw)],
                inline=True,
            ),
        ]
    )
    bad_firing = asyncio.run(NetOperations.fire(bad_net, "T", wait=True))
    assert bad_firing is not None and bad_firing.outcome is not None
    assert not bad_firing.outcome.landed and bad_firing.outcome.kind == "result"
    assert list(bad_net.place("Out").tokens) == []
    assert list(bad_net.place("In").tokens) == [seed_val]


@given(
    place_type=st.sampled_from((Optional[int], int | None, OptIntAlias, Any, object, Optional[list[int]])),
    must_carry=st.booleans(),
)
def test_unannotated_return_into_none_admitting_place_rule(place_type: Any, must_carry: bool) -> None:
    """in-python.md 13: arc that must carry a token into a place admitting None needs a return annotation."""
    arc = Arcs.output("out", "Out") if must_carry else Arcs.output("out", "Out", at_least=0, at_most=1)

    def unannotated(x: int):
        return None

    nodes = [
        Place("In", int, [1]),
        Place("Out", place_type),
        Transition("T", unannotated, inputs=[Arcs.take("x", "In")], outputs=[arc], inline=True),
    ]
    if must_carry:
        with pytest.raises((TypeError, ValueError)):
            NetOperations.build(nodes)
    else:
        net = NetOperations.build(nodes)
        firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert list(net.place("Out").tokens) == []


@given(
    place_type=st.sampled_from((Optional[int], Any, Optional[list[int]])),
    ret_kind=st.sampled_from(("none", "empty_list", "list_of_none")),
    arc_kind=st.sampled_from(("one", "zero_or_one", "zero_to_two", "one_to_any")),
)
def test_none_empty_list_and_list_of_none_semantics(
    place_type: Any,
    ret_kind: str,
    arc_kind: str,
) -> None:
    """Verify exact token counts for ``None``, ``[]``, and ``[None]`` (in-python.md 7, 9, 11, 12)."""
    is_list_place = place_type == Optional[list[int]]
    arc_map = {
        "one": {},
        "zero_or_one": {"at_least": 0, "at_most": 1},
        "zero_to_two": {"at_least": 0, "at_most": 2},
        "one_to_any": {"at_least": 1, "at_most": "any"},
    }
    ret_val = {"none": None, "empty_list": [], "list_of_none": [None]}[ret_kind]

    def function(x: int) -> Results:
        return Results(out=ret_val)

    net = NetOperations.build(
        [
            Place("In", int, [1]),
            Place("Out", place_type),
            Transition(
                "T",
                function,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out", **arc_map[arc_kind])],
                inline=True,
            ),
        ]
    )
    firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
    assert firing is not None and firing.outcome is not None

    # Oracle per in-python.md 7, 9, 11, 12:
    # - None: 0 tokens on 0..* arc; 1 None token on 1..* arc (since all these places admit None)
    # - []: 1 token ([]) at place of lists on 1 or 0..1; else 0 tokens (succeeds on 0..*, fails on 1..*)
    # - [None]: 1 token ([None]) at place of lists on 1 or 0..1 (fails type list[int] | None!);
    #           else 1 None token (succeeds on every arc here since min<=1<=max and place admits None!)
    if ret_kind == "none":
        if arc_kind in ("zero_or_one", "zero_to_two"):
            assert firing.outcome.landed and list(net.place("Out").tokens) == []
        else:
            assert firing.outcome.landed and list(net.place("Out").tokens) == [None]
    elif ret_kind == "empty_list":
        if is_list_place and arc_kind in ("one", "zero_or_one"):
            assert firing.outcome.landed and list(net.place("Out").tokens) == [[]]
        elif arc_kind in ("zero_or_one", "zero_to_two"):
            assert firing.outcome.landed and list(net.place("Out").tokens) == []
        else:
            assert not firing.outcome.landed and firing.outcome.kind == "result"
    else:  # list_of_none
        if is_list_place and arc_kind in ("one", "zero_or_one"):
            # [None] is treated as one token, which is not a list[int]
            assert not firing.outcome.landed and firing.outcome.kind == "result"
        else:
            assert firing.outcome.landed and list(net.place("Out").tokens) == [None]


@given(
    bad_ann=st.sampled_from((int, Optional[int], PassOn[int])),
    good_ann=st.sampled_from((list[int], list[Any], Results, Any)),
    bad_runtime=st.sampled_from((1, None, (1, 2))),
)
def test_batch_return_annotation_and_runtime_list_rule(
    bad_ann: Any,
    good_ann: Any,
    bad_runtime: Any,
) -> None:
    """in-python.md 19: batch transitions refuse scalar return annotations and non-list values."""
    bad_function = _make_annotated_function(bad_ann, True, lambda xs: [1], list[int])
    with pytest.raises((TypeError, ValueError)):
        NetOperations.build(
            [
                Place("In", int, [1]),
                Place("Out", int),
                Transition(
                    "B",
                    bad_function,
                    inputs=[Arcs.take("xs", "In", list_of=1)],
                    outputs=[Arcs.output("out", "Out")],
                    batch=True,
                    inline=True,
                ),
            ]
        )

    # Good annotation builds; returning a non-list value fails as it lands
    def run_bad(xs: list[int]) -> Any:
        return Results(out=bad_runtime) if good_ann is Results else bad_runtime

    run_bad.__annotations__ = {"xs": list[int], "return": good_ann}
    net = NetOperations.build(
        [
            Place("In", int, [1]),
            Place("Out", int),
            Transition(
                "B",
                run_bad,
                inputs=[Arcs.take("xs", "In", list_of=1)],
                outputs=[Arcs.output("out", "Out")],
                batch=True,
                inline=True,
            ),
        ]
    )
    firing = asyncio.run(NetOperations.fire(net, "B", wait=True))
    assert firing is not None and firing.outcome is not None
    assert not firing.outcome.landed and firing.outcome.kind == "result"
    assert list(net.place("In").tokens) == [1]


@given(n=st.integers(min_value=-10, max_value=10))
def test_by_type_routing_ambiguity_and_subclass_annotations(n: int) -> None:
    """in-python.md 8, 18: ambiguous by-type list routing fails; exact subclass return annotation is refused."""
    # [n] fits both place of int (as 1 element) and place of list[int] (as 1 token) -> fails at landing
    def ambiguous(x: int) -> Any:
        return [n]

    net = NetOperations.build(
        [
            Place("In", int, [n]),
            Place("Ints", int),
            Place("Lists", list[int]),
            Transition(
                "T",
                ambiguous,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("a", "Ints"), Arcs.output("b", "Lists")],
                inline=True,
            ),
        ]
    )
    firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
    assert firing is not None and firing.outcome is not None
    assert not firing.outcome.landed and firing.outcome.kind == "result"

    # Dog return annotation for Animal place is refused at build (in-python.md 18)
    def make_dog(x: int) -> Dog:
        return Dog("rex")

    with pytest.raises((TypeError, ValueError)):
        NetOperations.build(
            [
                Place("In", int, [n]),
                Place("Pets", Animal),
                Transition(
                    "T",
                    make_dog,
                    inputs=[Arcs.take("x", "In")],
                    outputs=[Arcs.output("p", "Pets")],
                    inline=True,
                ),
            ]
        )

    # Non-list union place (list[int] | list[str]) or Sequence[int] is NOT a place of lists (in-python.md 7)
    for non_list_type in (Union[list[int], list[str]], Sequence[int], tuple[int, ...]):
        def emit_empty(x: int) -> Results:
            return Results(out=[])

        n2 = NetOperations.build(
            [
                Place("In", int, [n]),
                Place("Out", non_list_type),
                Transition(
                    "T",
                    emit_empty,
                    inputs=[Arcs.take("x", "In")],
                    outputs=[Arcs.output("out", "Out", at_least=0, at_most=1)],
                    inline=True,
                ),
            ]
        )
        f2 = asyncio.run(NetOperations.fire(n2, "T", wait=True))
        assert f2 is not None and f2.outcome is not None and f2.outcome.landed
        assert list(n2.place("Out").tokens) == [], "[] means 0 tokens, not one [] token"


# --- 3. Token isolation: frozen vs mutable and Shared (in-python.md 5, 14) ---------------------


@given(
    val=st.integers(min_value=-50, max_value=50),
    nums=st.lists(st.integers(min_value=-10, max_value=10), max_size=5),
    extra=st.integers(min_value=100, max_value=200),
    token_kind=st.sampled_from(("dataclass", "pydantic", "list", "dict")),
    arc_does=st.sampled_from(("read", "take_and_fail")),
)
def test_mutating_non_frozen_token_in_transition_function_never_mutates_place_token(
    val: int,
    nums: list[int],
    extra: int,
    token_kind: str,
    arc_does: str,
) -> None:
    if token_kind == "dataclass":
        place_type: Any = MutableBox
        tok: Any = MutableBox(value=val, items=list(nums))
        snapshot: Any = MutableBox(value=val, items=list(nums))

        def mutate(t: MutableBox) -> None:
            t.value += 999
            t.items.append(extra)
            if arc_does == "take_and_fail":
                raise RuntimeError("fail after mutating")

    elif token_kind == "pydantic":
        place_type = MutableModel
        tok = MutableModel(value=val, items=list(nums))
        snapshot = MutableModel(value=val, items=list(nums))

        def mutate(t: MutableModel) -> None:
            t.value += 999
            t.items.append(extra)
            if arc_does == "take_and_fail":
                raise RuntimeError("fail after mutating")

    elif token_kind == "list":
        place_type = list[int]
        tok = list(nums)
        snapshot = list(nums)

        def mutate(t: list[int]) -> None:
            t.append(extra)
            if arc_does == "take_and_fail":
                raise RuntimeError("fail after mutating")

    else:
        place_type = dict[str, int]
        tok = {"v": val}
        snapshot = {"v": val}

        def mutate(t: dict[str, int]) -> None:
            t["v"] = extra
            t["injected"] = 1
            if arc_does == "take_and_fail":
                raise RuntimeError("fail after mutating")

    arc = Arcs.read("t", "P") if arc_does == "read" else Arcs.take("t", "P")
    net = NetOperations.build(
        [
            Place("P", place_type, [tok]),
            Transition("M", mutate, inputs=[arc], inline=True),
        ]
    )
    firing = asyncio.run(NetOperations.fire(net, "M", wait=True))
    assert firing is not None and firing.outcome is not None
    assert firing.outcome.landed == (arc_does == "read")
    # Resting / rolled-back token must equal the original snapshot!
    assert list(net.place("P").tokens) == [snapshot]


@given(
    local_nums=st.lists(st.integers(min_value=-10, max_value=10), max_size=4),
    shared_nums=st.lists(st.integers(min_value=-10, max_value=10), max_size=4),
    added=st.integers(min_value=50, max_value=99),
)
def test_shared_field_is_never_copied_while_sibling_mutable_field_is_isolated(
    local_nums: list[int],
    shared_nums: list[int],
    added: int,
) -> None:
    backing = list(shared_nums)
    tok = SharedHolder(label="orig", local_items=list(local_nums), shared_items=Shared(backing))
    observed_same_shared: list[bool] = []

    def function(h: SharedHolder) -> None:
        observed_same_shared.append(h.shared_items.value is backing)
        h.label = "changed"
        h.local_items.append(added)

    net = NetOperations.build(
        [
            Place("P", SharedHolder, [tok]),
            Transition("T", function, inputs=[Arcs.read("h", "P")], inline=True),
        ]
    )
    firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert observed_same_shared == [True]
    resting = net.place("P").tokens[0]
    assert resting.label == "orig"
    assert resting.local_items == local_nums
    assert resting.shared_items.value is backing


@given(
    val=st.integers(min_value=-20, max_value=20),
    nums=st.lists(st.integers(min_value=0, max_value=9), max_size=4),
)
def test_same_mutable_object_on_two_output_arcs_lands_as_independent_copies(
    val: int,
    nums: list[int],
) -> None:
    """in-python.md 14: one mutable object sent along two output arcs lands as copies."""
    def split(x: int) -> Results:
        box = MutableBox(value=val, items=list(nums))
        return Results(a=box, b=box)

    net = NetOperations.build(
        [
            Place("In", int, [1]),
            Place("A", MutableBox),
            Place("B", MutableBox),
            Transition(
                "Split",
                split,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("a", "A"), Arcs.output("b", "B")],
                inline=True,
            ),
        ]
    )
    firing = asyncio.run(NetOperations.fire(net, "Split", wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    a_tok = net.place("A").tokens[0]
    b_tok = net.place("B").tokens[0]
    assert a_tok == b_tok
    assert a_tok is not b_tok
    assert a_tok.items is not b_tok.items


# --- 4. PassOn mutation and equality rules (in-python.md 15) -----------------------------------


@given(
    val=st.integers(min_value=-50, max_value=50),
    nums=st.lists(st.integers(min_value=-10, max_value=10), max_size=4),
    mutate_before_pass=st.booleans(),
    token_kind=st.sampled_from(("mutable_dc", "mutable_pydantic", "list", "frozen_dc")),
)
def test_pass_on_rejects_mutated_copies_and_accepts_unchanged_ones(
    val: int,
    nums: list[int],
    mutate_before_pass: bool,
    token_kind: str,
) -> None:
    if token_kind == "frozen_dc":
        # Frozen tokens cannot be mutated; always lands unchanged and keeps id
        place_type: Any = FrozenBox
        tok: Any = FrozenBox(value=val, tags=("a",))
        snapshot: Any = FrozenBox(value=val, tags=("a",))
        actually_mutated = False

        def function(x: FrozenBox) -> PassOn[FrozenBox]:
            return PassOn(x)

    elif token_kind == "mutable_dc":
        place_type = MutableBox
        tok = MutableBox(value=val, items=list(nums))
        snapshot = MutableBox(value=val, items=list(nums))
        actually_mutated = mutate_before_pass

        def function(x: MutableBox) -> PassOn[MutableBox]:
            if mutate_before_pass:
                x.value += 1
            return PassOn(x)

    elif token_kind == "mutable_pydantic":
        place_type = MutableModel
        tok = MutableModel(value=val, items=list(nums))
        snapshot = MutableModel(value=val, items=list(nums))
        actually_mutated = mutate_before_pass

        def function(x: MutableModel) -> PassOn[MutableModel]:
            if mutate_before_pass:
                x.items.append(999)
            return PassOn(x)

    else:
        place_type = list[int]
        tok = list(nums)
        snapshot = list(nums)
        actually_mutated = mutate_before_pass

        def function(x: list[int]) -> PassOn[list[int]]:
            if mutate_before_pass:
                x.append(999)
            return PassOn(x)

    net = NetOperations.build(
        [
            Place("In", place_type, [tok]),
            Place("Out", place_type),
            Transition(
                "T",
                function,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out", passes_on="x")],
                inline=True,
            ),
        ]
    )
    orig_id = net.place("In").token_ids[0]
    firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
    assert firing is not None and firing.outcome is not None

    if actually_mutated:
        assert not firing.outcome.landed and firing.outcome.kind == "result"
        assert list(net.place("In").tokens) == [snapshot]
        assert net.place("In").token_ids == (orig_id,)
        assert list(net.place("Out").tokens) == []
    else:
        assert firing.outcome.landed
        assert list(net.place("In").tokens) == []
        assert list(net.place("Out").tokens) == [snapshot]
        assert net.place("Out").token_ids == (orig_id,)


@given(val=st.integers(min_value=-20, max_value=20))
def test_pass_on_refuses_class_without_custom_eq_and_fresh_equal_copy(val: int) -> None:
    """in-python.md 15: class with only object.__eq__ cannot be passed on, nor can a newly created equal object."""
    # Build-time refusal for -> PassOn[PlainNoEq]
    def annotated_no_eq(x: PlainNoEq) -> PassOn[PlainNoEq]:
        return PassOn(x)

    with pytest.raises((TypeError, ValueError)):
        NetOperations.build(
            [
                Place("In", PlainNoEq, [PlainNoEq(val)]),
                Place("Out", PlainNoEq),
                Transition(
                    "T",
                    annotated_no_eq,
                    inputs=[Arcs.take("x", "In")],
                    outputs=[Arcs.output("out", "Out", passes_on="x")],
                    inline=True,
                ),
            ]
        )

    # Landing-time refusal for PlainNoEq when returned via Results
    def unannotated_no_eq(x: PlainNoEq) -> Results:
        return Results(out=PassOn(x))

    net_no_eq = NetOperations.build(
        [
            Place("In", PlainNoEq, [PlainNoEq(val)]),
            Place("Out", PlainNoEq),
            Transition(
                "T",
                unannotated_no_eq,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out", passes_on="x")],
                inline=True,
            ),
        ]
    )
    f1 = asyncio.run(NetOperations.fire(net_no_eq, "T", wait=True))
    assert f1 is not None and f1.outcome is not None
    assert not f1.outcome.landed and f1.outcome.kind == "result"

    # Returning PassOn of a freshly built equal mutable object (not the handed one) fails!
    def fresh_equal(x: MutableBox) -> PassOn[MutableBox]:
        return PassOn(MutableBox(value=x.value, items=list(x.items)))

    net_fresh = NetOperations.build(
        [
            Place("In", MutableBox, [MutableBox(value=val, items=[1])]),
            Place("Out", MutableBox),
            Transition(
                "T",
                fresh_equal,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out", passes_on="x")],
                inline=True,
            ),
        ]
    )
    f2 = asyncio.run(NetOperations.fire(net_fresh, "T", wait=True))
    assert f2 is not None and f2.outcome is not None
    assert not f2.outcome.landed and f2.outcome.kind == "result"
