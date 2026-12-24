"""Unit tests pinning every copy of the list-value disposition rule.

The engine interprets a list value produced by a transition via the
destination place's type and the number its output arc declares:

  - a place of lists, whose type is a list type once a type alias,
    ``Annotated`` and ``Optional`` are looked through (NetCheck.holds_lists),
    along an arc of exactly 1 or 0 to 1 (NetCheck.at_most_one_along)
    -> the value IS the single token (an empty list is a real token there);
  - any other place, ``Any`` included, and a place of lists along an arc of
    any other number -> a list value is a BATCH unpacked element-wise (an
    empty list is an empty batch and deposits nothing).

That destination-dependent rule lives in one place —
NetCheck.value_disposition_for_place — from which the other sites derive, so
that they cannot drift apart:

  1. CompareTypes.between_value_and_type — element-wise generic matching
     (place-agnostic foundation)
  2. NetCheck.value_can_be_deposited — output routing by type, place by place
  3. NetCheck.ensure_token_type_matches_place_type — validation
  4. NetOperations._add_tokens_to_places — the deposit as a firing lands

One class per site pins its semantics under the rule above, at a place of
lists along an arc of exactly 1 (``tests/test_several_lists_along_one_arc.py``
has the arcs of other numbers); the consistency class asserts the sites agree
pairwise along both kinds of arc. Divergences these tests guard
against:

  - routing matched a batch of list-tokens to a list-typed place that the
    deposit then rejected;
  - a place typed bare ``list`` was treated as a batch destination by the
    validator and the deposit, though under the rule a list value there is a
    single token (``get_origin(list)`` is None, so the origin-based guards
    missed it).

On top of the per-site rules, a [] result given by type must find its one
output place. [] type-matches every place, but only a deposit where a list is
one token is observable, so ambiguity is counted over those matches — see
TestEmptyListByType for the three cases.

Out of scope on purpose: the input side. An empty place leaves a
transition not enabled even when the argument is list-typed and could accept [] — that
is classic Petri-net enablement semantics, not a copy of this rule.
"""

from collections.abc import Sequence
from typing import Annotated, Any, Optional, TypeAlias

import pytest

from petritype import Results
from petritype.core.net_components import (
    Arcs,
    NetCheck,
    NetOperations,
    Transition,
    Place,
    TransitionFailedError,
)
from petritype.core.type_comparisons import CompareTypes
from firing_helpers import fire_and_land

type Row = list[int]
OldRow: TypeAlias = list[int]

# A list type however it is wrapped: each is a place of lists.
WRAPPED_LISTS = [
    pytest.param(Row, id="a type alias"),
    pytest.param(OldRow, id="an old-style alias"),
    pytest.param(Annotated[list[int], "rows"], id="annotated"),
    pytest.param(Optional[list[int]], id="optional"),
    pytest.param(list[int] | None, id="a union with none"),
    pytest.param(Optional[Annotated[Row, "rows"]], id="an optional annotated alias"),
]

# None of these is a place of lists: a list there is its elements.
NOT_LISTS = [
    pytest.param(Any, id="any"),
    pytest.param(int, id="a plain type"),
    pytest.param(list[int] | str, id="a union with another type"),
    pytest.param(list[int] | list[str], id="a union of two list types"),
    pytest.param(Optional[list[int] | str], id="an optional union with another type"),
    pytest.param(Sequence[int], id="a sequence"),
    pytest.param(Optional[Sequence[int]], id="an optional sequence"),
    pytest.param(tuple[int, ...], id="a tuple"),
]


def depositable(value, places, several: bool = False) -> tuple[Place, ...]:
    """The places routing by type considers for ``value``: those it can be
    deposited at (``NetCheck.value_can_be_deposited``), in their order, along
    arcs of ``several`` or of at most one."""
    return tuple(place for place in places if NetCheck.value_can_be_deposited(value, place, several))


def _deposit(value, place: Place, **declares) -> list:
    """Route a single value into a single place through the deposit a firing makes as it lands,
    along an arc that declares ``declares`` (``Arcs.output``)."""
    NetOperations._add_tokens_to_places(
        Results(out=value),
        [Arcs.output("out", place.name, **declares)],
        {place.name: place},
    )
    return place.tokens


class TestCompareTypesOnListValues:
    """Site 1: the raw value-vs-type comparison.

    This layer is place-agnostic: it answers "is this value a T", nothing
    more. The batch leniency (an empty list acceptable at a scalar place)
    belongs to the layers above, so [] vs int must be False here.
    """

    def test_empty_list_matches_any_parameterized_list(self):
        assert CompareTypes.between_value_and_type([], list[int])
        assert CompareTypes.between_value_and_type([], list[str])

    def test_empty_list_matches_bare_list(self):
        assert CompareTypes.between_value_and_type([], list)

    def test_empty_list_does_not_match_scalar(self):
        assert not CompareTypes.between_value_and_type([], int)

    def test_populated_list_checked_element_wise(self):
        assert CompareTypes.between_value_and_type([1, 2], list[int])
        assert not CompareTypes.between_value_and_type(["a"], list[int])

    def test_list_of_lists_is_not_a_list_of_ints(self):
        assert not CompareTypes.between_value_and_type([[1], [2]], list[int])


class TestRoutingOnListValues:
    """Site 2: value_can_be_deposited decides candidate output places."""

    def test_empty_list_matches_scalar_place(self):
        place = Place('P', int)
        assert depositable([], (place,)) == (place,)

    def test_empty_list_matches_list_typed_place(self):
        place = Place('P', list[int])
        assert depositable([], (place,)) == (place,)

    def test_empty_list_matches_every_candidate(self):
        # Routing stays type-level by design: [] is depositable at every
        # place, so every place matches. What that means for a transition
        # with several output places is for landing to decide: it counts ambiguity
        # over the list-typed matches only, since a [] deposit anywhere else
        # is a no-op. Pinned in TestEmptyListByType.
        places = (Place('A', int), Place('B', list[int]), Place('C', str))
        assert depositable([], places) == places

    def test_batch_of_scalars_matches_scalar_place(self):
        place = Place('P', int)
        assert depositable([100], (place,)) == (place,)

    def test_whole_value_matches_list_typed_place(self):
        place = Place('P', list[int])
        assert depositable([100], (place,)) == (place,)

    def test_whole_value_matches_bare_list_place(self):
        place = Place('P', list)
        assert depositable([1, 2], (place,)) == (place,)

    def test_ambiguous_value_matches_both_interpretations(self):
        # [100] is simultaneously a batch of ints and a single list[int]
        # token; routing reports both, and a result given by type that fits
        # both is refused (ResultsByArc.by_type). Pins current behaviour.
        scalar = Place('Scalar', int)
        listy = Place('Listy', list[int])
        matched = depositable([100], (scalar, listy))
        assert set(p.name for p in matched) == {'Scalar', 'Listy'}

    def test_batch_of_list_tokens_does_not_match_list_typed_place(self):
        """Along an arc of at most one, a list-typed place takes the value as ONE
        token, never a batch.

        [[1, 2], [3]] is not a list[int], and the deposit refuses it with a
        TypeError — so routing claiming a match just moves the failure later
        and makes it inconsistent. Routing should report no match.
        """
        place = Place('P', list[int])
        assert depositable([[1, 2], [3]], (place,)) == ()


class TestValidatorOnListValues:
    """Site 3: ensure_token_type_matches_place_type, as used where a result
    given by output arc name lands."""

    def test_scalar_token_in_scalar_place(self):
        NetCheck.ensure_token_type_matches_place_type(1, Place('P', int))
        with pytest.raises(TypeError):
            NetCheck.ensure_token_type_matches_place_type("a", Place('P', int))

    def test_empty_batch_valid_at_scalar_place(self):
        NetCheck.ensure_token_type_matches_place_type([], Place('P', int))

    def test_batch_checked_element_wise_at_scalar_place(self):
        NetCheck.ensure_token_type_matches_place_type([1, 2], Place('P', int))
        with pytest.raises(TypeError):
            NetCheck.ensure_token_type_matches_place_type(["a"], Place('P', int))

    def test_list_tokens_checked_whole_at_list_typed_place(self):
        place = Place('P', list[int])
        NetCheck.ensure_token_type_matches_place_type([], place)
        NetCheck.ensure_token_type_matches_place_type([1, 2], place)
        with pytest.raises(TypeError):
            NetCheck.ensure_token_type_matches_place_type(["a"], place)
        with pytest.raises(TypeError):
            NetCheck.ensure_token_type_matches_place_type([[1], [2]], place)

    def test_empty_list_token_valid_in_bare_list_place(self):
        NetCheck.ensure_token_type_matches_place_type([], Place('P', list))

    def test_whole_list_token_valid_in_bare_list_place(self):
        """Bare ``list`` is a list type, so [1, 2] is a valid single token.

        The guard keys on get_origin(place.type), which is None for bare
        list, so the value is torn open as a batch and its int items are
        compared against ``list``.
        """
        NetCheck.ensure_token_type_matches_place_type([1, 2], Place('P', list))


class TestDepositOnListValues:
    """Site 4: add_tokens_to_places, the deposit as a firing lands."""

    def test_batch_extends_scalar_place(self):
        assert _deposit([1, 2], Place('P', int), count=2) == [1, 2]

    def test_empty_batch_deposits_nothing_at_scalar_place(self):
        assert _deposit([], Place('P', int), at_least=0, at_most="any") == []

    def test_mistyped_batch_into_scalar_place_raises(self):
        with pytest.raises(TypeError):
            _deposit(["a"], Place('P', int))

    def test_scalar_token_appends_to_scalar_place(self):
        assert _deposit(1, Place('P', int)) == [1]

    def test_none_deposits_nothing(self):
        assert _deposit(None, Place('P', int), at_least=0, at_most=1) == []

    def test_empty_list_is_a_real_token_at_list_typed_place(self):
        assert _deposit([], Place('P', list[int])) == [[]]

    def test_list_value_appends_whole_at_list_typed_place(self):
        assert _deposit([1, 2], Place('P', list[int])) == [[1, 2]]

    def test_batch_of_list_tokens_into_list_typed_place_raises(self):
        # Along an arc of exactly 1 the value is taken as ONE token, and
        # [[1, 2], [3]] is not a list[int].
        with pytest.raises(TypeError):
            _deposit([[1, 2], [3]], Place('P', list[int]))

    def test_empty_list_is_a_real_token_at_bare_list_place(self):
        assert _deposit([], Place('P', list)) == [[]]

    def test_list_value_appends_whole_at_bare_list_place(self):
        """Bare ``list`` is a list type, so [1, 2] is the token itself.

        The append-vs-extend guard special-cases bare list only for the
        empty value; a populated one falls into the extend branch and its
        int items are rejected against ``list``.
        """
        assert _deposit([1, 2], Place('P', list)) == [[1, 2]]


# (value, place type) pairs covering both interpretations at every place kind.
_CONSISTENCY_CASES = [
    pytest.param([], int, id="empty-into-int"),
    pytest.param([], list[int], id="empty-into-list[int]"),
    pytest.param([], list, id="empty-into-bare-list"),
    pytest.param([100], int, id="batch-into-int"),
    pytest.param([100], list[int], id="whole-into-list[int]"),
    pytest.param([1, 2], list, id="whole-into-bare-list"),
    pytest.param([[1, 2], [3]], list[int], id="list-batch-into-list[int]"),
    pytest.param(["a"], int, id="mistyped-into-int"),
    pytest.param([100], Optional[list[int]], id="whole-into-optional"),
    pytest.param([], Row, id="empty-into-alias"),
    pytest.param([[1, 2], [3]], Annotated[list[int], "rows"], id="list-batch-into-annotated"),
    pytest.param([1, 2], Any, id="batch-into-any"),
    pytest.param([1, 2], Sequence[int], id="batch-into-sequence"),
]


# The arcs a value goes along, each allowing every number the cases give: one of
# any number, where a list is its tokens at a place of lists too, and one of none
# or one, where a list is one token there; with what the arc's number tells the
# sites (``NetCheck.at_most_one_along``).
_ANY_NUMBER = ({"at_least": 0, "at_most": "any"}, True)
_NONE_OR_ONE = ({"at_least": 0, "at_most": 1}, False)
_ALONG_CASES = [
    *(pytest.param(*case.values, *_ANY_NUMBER, id=f"{case.id}-along-any-number") for case in _CONSISTENCY_CASES),
    *(
        pytest.param(*case.values, *_NONE_OR_ONE, id=f"{case.id}-along-none-or-one") for case in _CONSISTENCY_CASES
        if case.id not in ("batch-into-any", "batch-into-sequence")  # two tokens, more than the arc allows
    ),
]


class TestCrossSiteConsistency:
    """The sites must agree: a value routed somewhere must be depositable
    there, and the validator's verdict must match the deposit's, each told how
    the arc reads a list (``several``). The deposit goes along an arc that allows
    every number the value gives, so only its type is in question."""

    def test_the_arcs_read_as_the_sites_are_told(self):
        for declares, several in (_ANY_NUMBER, _NONE_OR_ONE):
            assert NetCheck.at_most_one_along(Arcs.output("out", "P", **declares), ()) is not several

    @pytest.mark.parametrize("value,place_type,declares,several", _ALONG_CASES)
    def test_routing_match_implies_deposit_accepts(self, value, place_type, declares, several):
        place = Place('P', place_type)
        matched = depositable(value, (place,), several)
        if not matched:
            return  # nothing routed, nothing to deposit — consistent
        _deposit(value, place, **declares)  # must not raise

    @pytest.mark.parametrize("value,place_type,declares,several", _ALONG_CASES)
    def test_validator_verdict_agrees_with_deposit(self, value, place_type, declares, several):
        def outcome(action) -> bool:
            try:
                action()
            except TypeError:
                return False
            return True

        validator_accepts = outcome(
            lambda: NetCheck.ensure_token_type_matches_place_type(
                value, Place('P', place_type), several
            )
        )
        deposit_accepts = outcome(lambda: _deposit(value, Place('P', place_type), **declares))
        assert validator_accepts == deposit_accepts


def emit_empty_int_list(x: int) -> list[int]:
    return []


def emit_empty_int_or_str_list(x: int) -> list[int] | list[str]:
    return []


# Un-annotated on purpose: no honest annotation covers "an empty batch for
# whichever scalar place" — `-> list[int]` fails the construction check
# against the str-typed output place. The scenario needs runtime routing.
def emit_empty(x):
    return []


def _net_returning_empty(function, outputs, declares=None, **construct_kwargs):
    """A minimal net: one int trigger token feeds `function`, whose []
    result its landing must arbitrate among `outputs` ((name, type) pairs),
    each output arc declaring `declares` (``Arcs.output``) if given."""
    return NetOperations.build([
        Place('Trigger', int, [1]),
        Transition(
            'Emit', function, inputs=[Arcs.take('x', 'Trigger')],
            outputs=[Arcs.output(name.lower(), name, **(declares or {})) for name, _ in outputs],
        ),
        *(Place(name, place_type) for name, place_type in outputs),
    ], **construct_kwargs)


class TestEmptyListByType:
    """A [] result given by type among several output places.

    [] type-matches every output place, but a deposit at a scalar-typed
    place, or along an arc of several into a list-typed one, is a no-op
    (disposition "nothing"), so genuine ambiguity is counted over the places
    where the deposit is observable — the list-typed ones along an arc of
    exactly 1 or 0 to 1:

      - no list-typed match      -> nothing to deposit anywhere: the firing
                                    succeeds and deposits nothing;
      - one list-typed match     -> fully determined: the [] token lands
                                    there;
      - several list-typed matches -> genuinely ambiguous: refused, and one
                                    value for several places is given by
                                    arc name (``Results``).

    A refusal fails the firing as it lands, so it surfaces as
    TransitionFailedError with the routing ValueError as __cause__. The
    transition functions that must reach landing are not annotated: an
    annotation that shows a list fitting two places is refused at build.
    """

    @pytest.mark.asyncio
    async def test_single_scalar_output_deposits_nothing(self):
        net = _net_returning_empty(emit_empty_int_list, [('Out', int)], declares=dict(at_least=0, at_most="any"))
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.place_named('Out').tokens == []

    @pytest.mark.asyncio
    async def test_all_scalar_outputs_deposit_nothing(self):
        net = _net_returning_empty(
            emit_empty, [('Ints', int), ('Strs', str)], declares=dict(at_least=0, at_most="any"),
        )
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.place_named('Ints').tokens == []
        assert net.place_named('Strs').tokens == []

    @pytest.mark.asyncio
    async def test_single_list_typed_output_receives_the_token(self):
        net = _net_returning_empty(
            emit_empty, [('Scalars', int), ('Lists', list[int])], declares=dict(at_least=0, at_most=1),
        )
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        assert net.place_named('Scalars').tokens == []
        assert net.place_named('Lists').tokens == [[]]

    @pytest.mark.asyncio
    async def test_multiple_list_typed_outputs_raise(self):
        net = _net_returning_empty(
            emit_empty_int_or_str_list, [('IntLists', list[int]), ('StrLists', list[str])]
        )
        with pytest.raises(TransitionFailedError) as excinfo:
            await fire_and_land(net, times=1)
        assert isinstance(excinfo.value.__cause__, ValueError)
        assert "fits more than one of its output arcs" in str(excinfo.value.__cause__)
        assert "Results(arc=value, ...)" in str(excinfo.value.__cause__)

    @pytest.mark.asyncio
    async def test_scalar_matches_do_not_rescue_genuine_ambiguity(self):
        # A scalar place among the candidates neither adds ambiguity nor
        # removes it — two list-typed matches still conflict.
        net = _net_returning_empty(
            emit_empty,
            [('Ints', int), ('IntLists', list[int]), ('StrLists', list[str])],
        )
        with pytest.raises(TransitionFailedError) as excinfo:
            await fire_and_land(net, times=1)
        assert isinstance(excinfo.value.__cause__, ValueError)

    @pytest.mark.asyncio
    async def test_multiple_list_typed_outputs_named_by_arc_each_get_their_own(self):
        def both(x: int) -> Results:
            empty: list = []
            return Results(intlists=empty, strlists=empty)

        net = _net_returning_empty(both, [('IntLists', list[int]), ('StrLists', list[str])])
        fired = await fire_and_land(net, times=1)
        assert fired == 1
        [ints], [strs] = net.place_named('IntLists').tokens, net.place_named('StrLists').tokens
        assert ints == [] and strs == [] and ints is not strs, "named for two arcs, the second lands a copy"


class TestWhatIsAPlaceOfLists:
    """``NetCheck.holds_lists``, which every rule that turns on a place of lists
    asks: a list type once a type alias, ``Annotated`` and ``Optional`` around it
    are looked through, and nothing else."""

    @pytest.mark.parametrize("place_type", [list, list[int], list[Any], Optional[list], *WRAPPED_LISTS])
    def test_a_list_type_however_wrapped_holds_lists(self, place_type):
        assert NetCheck.holds_lists(place_type)

    @pytest.mark.parametrize("place_type", NOT_LISTS)
    def test_no_other_type_does(self, place_type):
        assert not NetCheck.holds_lists(place_type)


class TestAWrappedPlaceOfLists:
    """A list along an output arc of exactly 1 into a place of lists whose type is
    wrapped is one token, an empty one included, as at a place of ``list[T]``; at
    a place of ``Any`` and at every other place it is its elements, as before."""

    @pytest.mark.parametrize("place_type", WRAPPED_LISTS)
    @pytest.mark.parametrize("value", [[1, 2], []], ids=["a list", "an empty list"])
    def test_a_list_lands_as_one_token(self, place_type, value):
        place = Place("P", place_type)
        assert NetCheck.value_disposition_for_place(value, place) == "token"
        assert _deposit(value, place) == [value]

    @pytest.mark.parametrize("place_type", NOT_LISTS)
    def test_a_list_elsewhere_is_its_elements(self, place_type):
        place = Place("P", place_type)
        assert NetCheck.value_disposition_for_place([1, 2], place) == "batch"
        assert NetCheck.value_disposition_for_place([], place) == "nothing"

    def test_a_list_at_a_place_of_any_lands_as_its_elements(self):
        assert _deposit([1, "a"], Place("P", Any), count=2) == [1, "a"]
        assert _deposit([], Place("P", Any), at_least=0, at_most=1) == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("place_type", WRAPPED_LISTS)
    @pytest.mark.parametrize("by", ["type", "name"])
    @pytest.mark.parametrize("value", [[1, 2], []], ids=["a list", "an empty list"])
    async def test_a_transition_function_s_list_lands_as_one_token_as_its_firing_lands(self, place_type, by, value):
        def emit(x: int) -> list[int] | Results:
            return value if by == "type" else Results(rows=value)

        net = NetOperations.build([
            Place("Trigger", int, [1]),
            Place("Rows", place_type),
            Transition("Emit", emit, inputs=[Arcs.take("x", "Trigger")], outputs=[Arcs.output("rows", "Rows")]),
        ])
        assert await fire_and_land(net, times=1) == 1
        assert net.place_named("Rows").tokens == [value]

    @pytest.mark.parametrize("place_type", [Optional[list[int]], list[int] | None, Optional[Row]])
    def test_none_at_a_place_of_optional_lists_lands_nothing_as_before(self, place_type):
        assert _deposit(None, Place("P", place_type), at_least=0, at_most=1) == []
