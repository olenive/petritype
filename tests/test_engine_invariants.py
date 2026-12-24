"""Regression tests for engine bugs found in a design review.

Each test guards against one of these bugs, holding the engine to the intended behaviour:

1. A sweep of the whole marking before each firing iterated the pydantic
   model itself (yielding (field_name, value) tuples), so it validated nothing.
   The sweep is gone: a token is checked once, where it enters, since a place's
   list is read-only to a program.
2. The landing discarded the CompareTypes booleans, so a mistyped token
   landed. (Through a firing this was masked: type-based routing rejects
   whole-value mistypes and a placement's tokens are checked as its pairs
   are judged, so the tests target the landing directly.)
3. The return-arc construction check read the place type via
   get_type_hints(place).get('type') (always None) instead of place.type,
   so mismatched return arcs constructed cleanly.
4. Tokens consumed at launch were silently lost when the transition function
   raised in flight; now the failure raises TransitionFailedError carrying
   the consumed tokens, which are back in their places.
5. execute_net(stop_after_n_firings=None) crashed on `>=` against None instead
   of running until no transition is enabled.
6. return_index was assigned by the construction helpers but ignored by the
   fire path. It is gone: a tuple is always one token, and a
   result for several outputs is given by arc name (``Results``).
7. ensure_token_type_matches_place_type treated any list token in a
   Place as a batch of tokens to check element-wise, so a place whose
   element type is itself a list (e.g. list[int]) rejected its own valid
   tokens. add_tokens_to_places already guarded this with get_origin; the
   validation path did not.
8. The pre-flight sweep classified a token *already resting* in a place with
   the deposit-side disposition rule, so a list mistakenly sitting in a scalar
   place (e.g. [1, 2] in an int place) was read as a batch and validated
   element-wise instead of being flagged as a mistyped whole token. A value put
   into a place is one token; the check where it enters must agree with the
   place's own construction validator (check_type_matches_tokens), which checks
   each token whole.
"""

import pytest
from petritype import Results
from petritype.core.net_components import (
    Arcs,
    NestedNets,
    NetCheck,
    NetOperations,
    Transition,
    Place,
    TransitionFailedError,
)
from firing_helpers import fire_and_land


def identity(x: int) -> int:
    return x


def increment(x: int) -> int:
    return x + 1


def stringify(x: int) -> str:
    return str(x)


def explode(x: int) -> int:
    raise RuntimeError("boom")


def emit_int_and_str() -> tuple[int, str]:
    return (1, "a")


def generate_list_of_integers(n: int) -> list[int]:
    return [100 + x for x in range(n)]


# Un-annotated on purpose, mirroring the pass-through in
# examples/special_cases/returning_empty_list.py that these tests reproduce.
def pass_through_list(lst):
    return lst


class TestAMistypedTokenNeverRests:
    """Issue 1: a mistyped token in a built net's place. It is refused where it
    would enter, so no firing meets it."""

    def _net(self):
        return NetOperations.build([
            Place('Input', int, [1]),
            Transition(
                'Identity', identity,
                inputs=[Arcs.take('x', 'Input')],
                outputs=[Arcs.output("output", 'Output')],
            ),
            Place('Output', int),
        ], exposed=True)

    def test_user_code_cannot_append_one(self):
        net = self._net()
        with pytest.raises(TypeError):
            net.place_named('Input').tokens.append("not an int")
        assert net.place_named('Input').tokens == [1]

    def test_the_library_refuses_one_where_it_enters(self):
        net = self._net()
        with pytest.raises(TypeError):
            NestedNets.put(net, 'Input', ["not an int"])
        assert net.place_named('Input').tokens == [1] and net.next_token_id == 2

    @pytest.mark.asyncio
    async def test_fire_and_step_go_on_with_the_tokens_that_entered(self):
        for launch in (NetOperations.fire, NetOperations.step):
            net = self._net()
            with pytest.raises(TypeError):
                NestedNets.put(net, 'Input', ["not an int"])
            assert await launch(net, wait=True)
            assert net.place_named('Output').tokens == [1]


class TestOutputTypeEnforcement:
    """The landing checks every token against its place's type, so a mistyped
    token raises with no place changed. Exercised directly: the landing is the
    defence, whatever routed the token there."""

    def test_mistyped_scalar_token_raises(self):
        place = Place('Output', int)
        with pytest.raises(TypeError):
            NetOperations._add_tokens_to_places(
                Results(output="not an int"),
                [Arcs.output('output', 'Output')],
                {'Output': place},
            )
        assert place.tokens == []

    def test_mistyped_list_of_tokens_raises(self):
        place = Place('Output', int)
        with pytest.raises(TypeError):
            NetOperations._add_tokens_to_places(
                Results(output=["a", "b"]),  # extended element-wise into an int place
                [Arcs.output('output', 'Output')],
                {'Output': place},
            )
        assert place.tokens == []


class TestReturnArcConstructionCheck:
    """Issue 3: a return arc with a mismatched type must fail construction."""

    def test_mismatched_return_arc_rejected_at_construction(self):
        with pytest.raises(TypeError):
            NetOperations.build([
                Place('Input', int, [1]),
                Transition(
                    'Stringify', stringify,
                    inputs=[Arcs.take('x', 'Input')],
                    outputs=[Arcs.output("output", 'Output')],
                ),
                Place('Output', int),  # int place fed a str return
            ])

    def test_control_argument_arc_mismatch_already_rejected(self):
        # Control (passes today): the argument-arc check reads place.type
        # correctly, so the same mismatch on the input side does raise. The
        # return-arc check above should behave identically.
        with pytest.raises(TypeError):
            NetOperations.build([
                Place('Input', str, ["a"]),
                Transition(
                    'Identity', identity,
                    inputs=[Arcs.take('x', 'Input')],
                    outputs=[Arcs.output("output", 'Output')],
                ),  # x: int
                Place('Output', int),
            ])


class TestFailedFiringSemantics:
    """Issue 4: a failed firing must not silently destroy consumed tokens: the
    raised TransitionFailedError carries them, and they are back in their places.
    """

    def _exploding_net(self, **construct_kwargs):
        return NetOperations.build([
            Place('Input', int, [42]),
            Transition('Explode', explode, inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output("output", 'Output')]),
            Place('Output', int),
        ], **construct_kwargs)

    @pytest.mark.asyncio
    async def test_failure_raises_error_carrying_consumed_tokens(self):
        net = self._exploding_net()
        with pytest.raises(TransitionFailedError) as excinfo:
            await fire_and_land(net, times=1)
        assert excinfo.value.transition_name == 'Explode'
        assert excinfo.value.consumed == {'x': 42}
        assert isinstance(excinfo.value.__cause__, RuntimeError)
        assert net.place_named('Input').tokens == [42]


class TestATupleIsOneToken:
    """Issue 6: a tuple is always one token, never split by
    position; a result for several outputs is given by arc name."""

    @pytest.mark.asyncio
    async def test_a_tuple_lands_as_one_token_in_a_place_of_tuples(self):
        net = NetOperations.build([
            # Not annotated, so that the build does not refuse the place of ints no tuple fits.
            Transition('Emit', lambda: (1, "a"), outputs=[
                Arcs.output('pairs', 'Pairs'), Arcs.output('ints', 'Ints', at_least=0, at_most=1),
            ]),
            Place('Pairs', tuple[int, str]),
            Place('Ints', int),
        ])
        fired = await fire_and_land(net, times=1)
        updated_net = net
        assert fired == 1
        assert updated_net.place_named('Pairs').tokens == [(1, "a")]
        assert updated_net.place_named('Ints').tokens == []

    def test_a_tuple_annotation_fits_no_place_of_its_elements(self):
        with pytest.raises(TypeError, match="does not match return type"):
            NetOperations.build([
                Transition(
                    'Emit', emit_int_and_str, outputs=[Arcs.output('ints', 'Ints'), Arcs.output('strs', 'Strs')],
                ),
                Place('Ints', int),
                Place('Strs', str),
            ])

    @pytest.mark.asyncio
    async def test_a_result_for_several_outputs_is_given_by_arc_name(self):
        def emit() -> Results:
            return Results(ints=1, strs="a")

        net = NetOperations.build([
            Transition('Emit', emit, outputs=[Arcs.output('ints', 'Ints'), Arcs.output('strs', 'Strs')]),
            Place('Ints', int),
            Place('Strs', str),
        ])
        await fire_and_land(net, times=1)
        assert net.place_named('Ints').tokens == [1] and net.place_named('Strs').tokens == ["a"]


class TestUnboundedExecution:
    """Issue 5: stop_after_n_firings=None means run until nothing is enabled."""

    @pytest.mark.asyncio
    async def test_stop_after_n_firings_none_runs_to_completion(self):
        net = NetOperations.build([
            Place('Input', int, [1, 2, 3]),
            Transition('Inc', increment, inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output("output", 'Output')]),
            Place('Output', int),
        ])
        fired = await fire_and_land(net, times=None)
        updated_net = net
        assert fired == 3
        assert updated_net.place_named('Input').tokens == []
        assert updated_net.place_named('Output').tokens == [2, 3, 4]


class TestListTypedPlaceValidation:
    """Issue 7: a place whose element type is a list rejects its own tokens.

    ensure_token_type_matches_place_type sees `isinstance(token, list)` on a
    Place and assumes the list is a batch to validate element-wise. For
    a place declared list[int], the valid token [100] is torn open and 100 is
    compared against list[int], which fails. add_tokens_to_places gets this
    right (it checks `get_origin(place.type) is not list` before extending), so
    the token is written successfully and the *next* execute_net call dies on
    its up-front sweep — the net appears to stop after one step.

    Mirrors examples/special_cases/returning_empty_list.py.
    """

    def _list_of_lists_net(self):
        net = NetOperations.build([
            Place('Input Number', int, [1, 2, 0, 3]),
            Transition(
                'Generate', generate_list_of_integers,
                inputs=[Arcs.take('n', 'Input Number')],
                outputs=[Arcs.output("integer_lists", 'Integer Lists')],
            ),
            Place('Integer Lists', list[int]),
            Transition(
                'Pass Through', pass_through_list,
                inputs=[Arcs.take('lst', 'Integer Lists')],
                outputs=[Arcs.output("final_output", 'Final Output', at_least=0, at_most="any")],
            ),
            Place('Final Output', int),
        ])
        return net

    def test_list_token_in_list_typed_place_is_valid(self):
        place = Place('Integer Lists', list[int], [[100], [100, 101], []])
        NetCheck.ensure_token_type_matches_place_type([100], place)

    def test_a_put_accepts_list_tokens_at_a_list_typed_place(self):
        net = NetOperations.build([
            Place('Integer Lists', list[int], [[100], [100, 101], []]),
            Transition(
                'Pass Through', pass_through_list,
                inputs=[Arcs.take('lst', 'Integer Lists')],
                outputs=[Arcs.output("final_output", 'Final Output')],
            ),
            Place('Final Output', int),
        ], exposed=True)
        NestedNets.put(net, 'Integer Lists', [[7], []])
        assert net.place_named('Integer Lists').tokens == [[100], [100, 101], [], [7], []]

    def test_genuinely_mistyped_token_in_list_typed_place_still_raises(self):
        """The guard must not degrade into accepting anything list-shaped."""
        place = Place('Integer Lists', list[int])
        with pytest.raises(TypeError):
            NetCheck.ensure_token_type_matches_place_type(["a", "b"], place)

    @pytest.mark.asyncio
    async def test_stepping_one_transition_at_a_time_reaches_completion(self):
        """The bug's visible symptom, as the notebooks hit it.

        The up-front sweep runs once per execute_net call, so a single
        stop_after_n_firings=None call never revalidates the tokens it writes and
        sails through. Stepping — repeated stop_after_n_firings=1 calls, which is
        what the notebooks' fire_one does — re-sweeps every call and dies on
        the token the previous step legitimately wrote.
        """
        net = self._list_of_lists_net()
        fired_total = 0
        for _ in range(20):
            fired = await fire_and_land(net, times=1)
            if not fired:
                break
            fired_total += fired
        assert fired_total == 8

    @pytest.mark.asyncio
    async def test_net_runs_to_completion_and_empty_list_yields_no_tokens(self):
        net = self._list_of_lists_net()
        fired = await fire_and_land(net, times=None)
        updated_net = net
        # 4 Generate firings + 4 Pass Through firings.
        assert fired == 8
        assert updated_net.place_named('Input Number').tokens == []
        assert updated_net.place_named('Integer Lists').tokens == []
        # Input 0 produced [], which contributes nothing to Final Output; the
        # other three inputs contribute 1 + 2 + 3 = 6 tokens.
        assert updated_net.place_named('Final Output').tokens == [
            100, 100, 101, 100, 101, 102,
        ]


class TestResidentTokenIsNeverABatch:
    """Issue 8: a list resting in a scalar place.

    value_disposition_for_place is the deposit-side rule — at a *destination*,
    a list arriving at a scalar place is a batch to unpack. A token put into a
    place by the program is exactly one token, so 'batch' is a category error
    there (``NestedNets.put``, ``ensure_resident_token_type_matches_place_type``).

    The place's own construction validator (check_type_matches_tokens) checks
    each token whole, and a place's list is read-only afterwards. These tests pin
    that the check where a token enters agrees with the construction validator
    rather than the deposit rule.
    """

    def test_construction_validator_rejects_list_in_scalar_place(self):
        # Baseline: the direct path is already closed at place construction ...
        with pytest.raises(TypeError):
            Place('Scalar', int, [[1, 2]])

    def test_nothing_slips_past_the_places_own_validator(self):
        # ... and the place's list cannot be changed afterwards.
        place = Place('Scalar', int)
        with pytest.raises(TypeError):
            place.tokens.append([1, 2])
        assert place.tokens == []

    def test_a_put_into_a_built_net_refuses_a_list_at_a_scalar_place(self):
        # The program's way in: a put, whose check must fire.
        net = NetOperations.build([Place('Scalar', int)], exposed=True)
        with pytest.raises(TypeError):
            NestedNets.put(net, 'Scalar', [[1, 2]])
        assert net.place_named('Scalar').tokens == []

    def test_resident_check_treats_list_as_one_whole_token(self):
        # The unit under the sweep: a list resident in a scalar place is one
        # (mistyped) token, not a batch to validate element-wise.
        place = Place('Scalar', int)
        with pytest.raises(TypeError):
            NetCheck.ensure_resident_token_type_matches_place_type([1, 2], place)

    def test_scalar_place_still_accepts_its_own_scalar_tokens(self):
        # The fix must not reject legitimately-typed tokens.
        net = NetOperations.build([Place('Scalar', int, [1, 2, 3])], exposed=True)
        NestedNets.put(net, 'Scalar', [4])
        assert net.place_named('Scalar').tokens == [1, 2, 3, 4]

    def test_list_typed_place_still_accepts_its_own_list_tokens(self):
        # A list put into a list-typed place is a valid whole token, unaffected.
        net = NetOperations.build([Place('Lists', list[int], [[1, 2], []])], exposed=True)
        NestedNets.put(net, 'Lists', [[3]])
        assert net.place_named('Lists').tokens == [[1, 2], [], [3]]
