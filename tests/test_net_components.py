import pytest
from pydantic import BaseModel
from typing import Any, Optional, Union
from petritype import Results
from petritype.core.net_components import (
    Arcs,
    Key,
    NetCheck,
    NetOperations,
    Place,
)


def add_tokens(tokens: dict[str, Any], places: dict[str, Place], **declares: Any) -> dict:
    """``NetOperations._add_tokens_to_places`` with an output arc to each place,
    named after it and declaring ``declares`` (``Arcs.output``), and ``tokens``
    given along those arcs by place name."""
    return NetOperations._add_tokens_to_places(
        Results(**tokens), [Arcs.output(name, name, **declares) for name in places], places,
    )


def depositable(value: Any, places) -> tuple[Place, ...]:
    """The places ``value`` can be deposited at (``NetCheck.value_can_be_deposited``),
    in their order."""
    return tuple(place for place in places if NetCheck.value_can_be_deposited(value, place))


class TestPositionalArgsBaseModel:

    def test_rejects_extra_and_duplicate_args(self):
        # Too many positional args
        with pytest.raises(TypeError, match="at most"):
            Key(str, str, "extra_arg")

        # Duplicate positional and keyword arg
        with pytest.raises(TypeError, match="multiple values"):
            Place("P", int, name="Other")


class TestNetCheck:

    def test_between_value_and_places_all_match(self):
        places = [
            Place(name='place1', type=int),
            Place(name='place2', type=int),
            Place(name='place3', type=int)
        ]
        value = 42
        result = depositable(value, places)
        assert list(result) == places

    def test_between_value_and_places_some_match(self):
        places = [
            Place(name='place1', type=int),
            Place(name='place2', type=str),
            Place(name='place3', type=int)
        ]
        value = 42
        result = depositable(value, places)
        assert list(result) == [places[0], places[2]]

    def test_between_value_and_places_none_match(self):
        places = [
            Place(name='place1', type=str),
            Place(name='place2', type=str),
            Place(name='place3', type=str)
        ]
        value = 42
        result = depositable(value, places)
        assert list(result) == []

    def test_between_value_and_places_with_optional_types(self):
        places = [
            Place(name='place1', type=Optional[int]),
            Place(name='place2', type=Optional[str]),
            Place(name='place3', type=Optional[int])
        ]
        value = None
        result = depositable(value, places)
        assert list(result) == places

        value = 42
        result = depositable(value, places)
        assert list(result) == [places[0], places[2]]

    @pytest.mark.parametrize(
        "value, expected_indices",
        [
            # Note: check_type accepts ints as floats, so int 42 matches Union[str, float]
            (42, [0, 2]),  # We don't want int to match float here.
            (3.14, [1, 2]),  # We don't want float to match int here.
            ("test", [0, 1]),  # matches place1 (Union[int, str]), place2 (Union[str, float])
        ]
    )
    def test_between_value_and_places_with_union_types(self, value, expected_indices):
        places = [
            Place(name='place0', type=Union[int, str]),
            Place(name='place1', type=Union[str, float]),
            Place(name='place2', type=Union[int, float])
        ]
        result = depositable(value, places)
        expected_places = [places[i] for i in expected_indices]
        assert list(result) == expected_places

    def test_value_can_be_deposited_debug_01(self):
        type DBKey = str
        type DBValue = str
        type DBKeyValuePair = tuple[DBKey, DBValue]
        potential_places = (
            Place(name='CachedValueFound', type=DBKeyValuePair, tokens=[]),
            Place(name='KeyForDBRetrieval', type=DBKey, tokens=[])
        )
        expected = (Place(name='KeyForDBRetrieval', type=DBKey, tokens=[]),)
        result = depositable('h_0', potential_places)
        assert result == expected

    def test_value_can_be_deposited_inside_list(self):
        """If the given value is a list and the place is of type Place, check if the inner types match."""
        places = [
            Place(name='place_0', type=int),  # Matches because the returned value can be unpacked to int tokens
            Place(name='place_1', type=list[int]),  # Also matches as the token could be a list[int] instance.
            Place(name='place_2', type=int),  # Same as place1
            Place(name='place_3', type=list[str]),
            Place(name='place_4', type=str),
        ]
        result = depositable([42, 43], places)
        # Matches are returned in place-declaration order (order is not significant to
        # routing, which deposits into a name-keyed dict): the two int places take the
        # list as a batch, the list[int] place takes it as one whole token.
        assert list(result) == [places[0], places[1], places[2]]

    @pytest.mark.parametrize(
        "value, expected_indices",
        [
            ("hello", [0]),  # str matches place1 (type=str)
            (100, [1]),      # int matches place2 (type=int)
            (3.14, [2]),     # float matches place3 (type=float)
        ]
    )
    def test_value_can_be_deposited_str_int_float_case(self, value, expected_indices):
        places = [
            Place(name='place1', type=str),
            Place(name='place2', type=int),
            Place(name='place3', type=float),
        ]
        result = depositable(value, places)
        expected_places = [places[i] for i in expected_indices]
        assert list(result) == expected_places

    def test_value_can_be_deposited_when_comparing_an_empty_list_case_01(self):
        """At run time we do not know if the empty list matches list[str] or list[int].
        We do know that an empty list is not itself a token here because there are no
        places which could accept a type of list[list] (or just list).
        """
        places = [
            Place(name='transactions', type=str, tokens=[]),
            Place(name='transaction_list', type=list[str], tokens=[]),
            Place(name='transaction_count', type=list[int], tokens=[]),
            Place(name='amounts', type=float, tokens=[]),
        ]
        result = depositable([], places)
        assert list(result) == places

    def test_value_can_be_deposited_when_comparing_an_empty_list_case_02(self):
        """An empty list is potentially compatible with places typed as list or list of lists."""
        places = [
            Place(name='strings', type=str, tokens=[]),
            Place(name='mixed_list', type=list, tokens=[[1], ["a", "b"]]),
            Place(name='nested_list', type=list[list], tokens=[[[1]], [["a", "b"]]]),
            Place(name='integers', type=int, tokens=[]),
        ]
        result = depositable([], places)
        assert list(result) == places

    def test_value_can_be_deposited_with_empty_list_debug_01a(self):

        class A(BaseModel):
            id: int

        places = [
            Place(name='strings', type=str, tokens=["a", "b"]),
            Place(name="list_of_A", type=list[A], tokens=[[A(id=1)], [A(id=2)]]),
        ]
        result = depositable([], places)
        assert list(result) == places

    def test_value_can_be_deposited_with_empty_list_debug_01b(self):
        places = [
            Place(name='Final Output', type=int, tokens=[100, 101, 102]),
        ]
        result = depositable([], places)
        assert list(result) == places

    def test_value_can_be_deposited_with_empty_list_debug_03b(self):
        """Returned type is list[T] and the places are of types list[T] and just T."""

        class T(BaseModel):
            id: int

        places = [
            Place(name='strings', type=str, tokens=[]),
            Place(name='mixed_list', type=list, tokens=[[1], ["a", "b"]]),
            Place(name='nested_list', type=list[list], tokens=[[[1]], [["a", "b"]]]),
            Place(name='integers', type=int, tokens=[]),
            Place(name='list_of_T', type=list[T], tokens=[[T(id=1)], [T(id=2)]]),
            Place(name='just_T', type=T, tokens=[T(id=3), T(id=4)]),
        ]
        result = depositable([T(id=10), T(id=11)], places)
        assert list(result) == [places[1], places[4], places[5]]

class TestNetOperations:

    def test_add_tokens_to_places_single_token_to_single_place(self):
        """Test adding a single token to a single place."""
        place = Place(name='place1', type=int, tokens=[])
        place_names_to_nodes = {'place1': place}
        tokens_to_add = {'place1': 42}
        result = add_tokens(tokens_to_add, place_names_to_nodes)
        expected = {'place1': place}
        assert place.tokens == [42]
        assert result == expected

    def test_add_tokens_to_places_list_tokens_to_single_place_extend(self):
        """Test adding a list of tokens to a single place (should extend)."""
        place = Place(name='place1', type=int, tokens=[1, 2, 3])
        place_names_to_nodes = {'place1': place}
        tokens_to_add = {'place1': [42, 43, 44]}
        result = add_tokens(tokens_to_add, place_names_to_nodes, count=3)
        expected = {'place1': place}
        assert place.tokens == [1, 2, 3, 42, 43, 44]
        assert result == expected

    @pytest.mark.parametrize(
        "initial_tokens, expected_tokens",
        (
            ([], [[42, 43, 44]]),
            ([[], []], [[], [], [42, 43, 44]]),
            ([[1, 2, 3]], [[1, 2, 3], [42, 43, 44]]),
            ([[1, 2], [3, 4]], [[1, 2], [3, 4], [42, 43, 44]]),
            ([[1, 2, 3], [4, 5]], [[1, 2, 3], [4, 5], [42, 43, 44]])
        )
    )
    def test_add_tokens_to_places_list_type_to_single_place_append(self, initial_tokens, expected_tokens):
        """Test adding a list to a place that expects list type (should append)."""
        place = Place(name='place1', type=list[int], tokens=initial_tokens)
        place_names_to_nodes = {'place1': place}
        tokens_to_add = {'place1': [42, 43, 44]}
        result = add_tokens(tokens_to_add, place_names_to_nodes)
        expected = {'place1': place}
        assert place.tokens == expected_tokens
        assert result == expected

    def test_add_tokens_to_places_empty_list_to_unparameterised_list_type(self):
        """Test adding an empty list to a place with type=list (unparameterised).

        This is the follow-up test case for test_value_can_be_deposited_when_comparing_an_empty_list_case_02.
        When a place has type=list (not list[T]), an empty list token is appended as a single element.
        """
        place = Place(name='place1', type=list, tokens=[[1], ["a", "b"]])
        place_names_to_nodes = {'place1': place}
        tokens_to_add = {'place1': []}
        result = add_tokens(tokens_to_add, place_names_to_nodes)
        expected = {'place1': place}
        # The empty list is appended as a token (a single element), not extended
        assert place.tokens == [[1], ["a", "b"], []]
        assert result == expected

    def test_add_tokens_to_places_empty_list_to_two_parameterised_list_type(self):
        """This would probably require a distribution function to disambiguate."""
        place_names_to_nodes = {
            "place1": Place(name='place1', type=list[int], tokens=[[1, 2], [3, 4]]),
            "place2": Place(name='place2', type=list[str], tokens=[["a", "b"], ["c"]])
        }
        tokens_to_add = {'place1': [], 'place2': []}
        add_tokens(tokens_to_add, place_names_to_nodes)
        assert place_names_to_nodes['place1'].tokens == [[1, 2], [3, 4], []]
        assert place_names_to_nodes['place2'].tokens == [["a", "b"], ["c"], []]

    def test_add_tokens_to_places_raises_for_a_name_that_is_no_output_arc_and_lands_nothing(self):
        place1 = Place(name='place1', type=int, tokens=[])
        place_names_to_nodes = {'place1': place1}
        with pytest.raises(ValueError, match="the result names 'place2', which is not an output arc"):
            NetOperations._add_tokens_to_places(
                Results(place1=1, place2=2), [Arcs.output('place1', 'place1')], place_names_to_nodes,
            )
        assert place1.tokens == []

    @pytest.mark.parametrize(
        "token_value, place_type, copied",
        [
            (42, int, False),
            ("hello", str, False),
            ([1, 2, 3], list[int], True),
            ({'key': 'value'}, dict, True),
            ((1, 2), tuple, False),
            ([{'a': 1}, {'b': 2}], list[dict[str, int]], True),
        ]
    )
    def test_add_tokens_to_places_one_token_named_for_two_arcs_is_copied_unless_frozen(
        self, token_value, place_type, copied
    ):
        """The same token named for two arcs: the second gets a deep copy, unless
        the token is frozen, when both get the token itself."""
        place1 = Place(name='place1', type=place_type, tokens=[])
        place2 = Place(name='place2', type=place_type, tokens=[])
        place_names_to_nodes = {'place1': place1, 'place2': place2}
        tokens_to_add = {'place1': token_value, 'place2': token_value}
        result = add_tokens(tokens_to_add, place_names_to_nodes)
        assert place1.tokens == [token_value]
        assert place2.tokens == [token_value]
        assert len(result) == 2
        assert place1.tokens[0] is token_value
        assert (place2.tokens[0] is not token_value) == copied

    @pytest.mark.parametrize(
        "place_configs, tokens_dict, expected_results",
        [
            # Different basic types
            (
                [('place1', int), ('place2', str)],
                {'place1': 42, 'place2': 'hello'},
                {'place1': [42], 'place2': ['hello']}
            ),
            (
                [('place1', str), ('place2', str)],
                {'place1': "123", 'place2': 'hello'},
                {'place1': ["123"], 'place2': ['hello']}
            ),
            # Three places with different types
            (
                [('place1', int), ('place2', str), ('place3', float)],
                {'place1': 100, 'place2': 'world', 'place3': 3.14},
                {'place1': [100], 'place2': ['world'], 'place3': [3.14]}
            ),
            # Mixed with lists
            (
                [('place1', list[int]), ('place2', int)],
                {'place1': [1, 2, 3], 'place2': 99},
                {'place1': [[1, 2, 3]], 'place2': [99]}
            ),
            # Multiple places with mixed types
            (
                [('place1', str), ('place2', dict), ('place3', list[int])],
                {'place1': 'test', 'place2': {'x': 1}, 'place3': [7, 8]},
                {'place1': ['test'], 'place2': [{'x': 1}], 'place3': [[7, 8]]}
            ),
        ]
    )
    def test_add_tokens_to_places_different_tokens_to_multiple_places(
        self, place_configs, tokens_dict, expected_results
    ):
        """Test adding different tokens to multiple places."""
        places = {name: Place(name=name, type=ptype, tokens=[])
                  for name, ptype in place_configs}
        result = add_tokens(tokens_dict, places)
        for place_name, expected_tokens in expected_results.items():
            assert places[place_name].tokens == expected_tokens
        assert len(result) == len(expected_results)

    @pytest.mark.parametrize(
        "list_value, place_type, expected_tokens",
        [
            ([42, 43], int, [42, 43]),  # Int list batched into a scalar place
            (['a', 'b', 'c'], str, ['a', 'b', 'c']),  # String list batched
            ([1.5, 2.5, 3.5], float, [1.5, 2.5, 3.5]),  # Float list batched
            ([1, 2, 3, 4, 5], int, [1, 2, 3, 4, 5]),  # Longer batch
            # A list arriving at a list-typed place is one whole token, not a batch.
            ([[1, 2], [3, 4]], list, [[[1, 2], [3, 4]]]),  # Nested lists -> single token
            ([{'x': 1}, {'y': 2}], dict, [{'x': 1}, {'y': 2}]),  # Dicts batched into a dict place
        ]
    )
    def test_add_tokens_to_places_one_list_named_for_two_arcs(
        self, list_value, place_type, expected_tokens
    ):
        """One list named for two arcs: each place gets its tokens, and the
        second's are copies unless frozen."""
        place1 = Place(name='place1', type=place_type, tokens=[])
        place2 = Place(name='place2', type=place_type, tokens=[])
        place_names_to_nodes = {'place1': place1, 'place2': place2}
        tokens_to_add = {'place1': list_value, 'place2': list_value}

        result = add_tokens(tokens_to_add, place_names_to_nodes, count=len(expected_tokens))

        assert place1.tokens == expected_tokens
        assert place2.tokens == expected_tokens
        for first, second in zip(place1.tokens, place2.tokens):
            frozen = isinstance(first, (int, float, str))
            assert (first is second) == frozen
        assert len(result) == 2

    @pytest.mark.parametrize(
        "initial_tokens, place_type",
        [
            ([], int),  # Empty place
            ([], str),
            ([1, 2, 3], int),  # Place with existing tokens
            (['a', 'b'], str),
            ([[1, 2]], list),  # Place with nested structure
        ]
    )
    def test_add_tokens_to_places_empty_results(self, initial_tokens, place_type):
        """An empty result, every arc left out: no place changes."""
        place = Place(name='place1', type=place_type, tokens=initial_tokens.copy())
        place_names_to_nodes = {'place1': place}
        tokens_to_add = {}

        result = add_tokens(tokens_to_add, place_names_to_nodes, at_least=0, at_most=1)

        assert place.tokens == initial_tokens
        assert len(result) == 0

    @pytest.mark.parametrize(
        "place_type, initial_tokens",
        [
            (Optional[int], []),  # Empty place with optional int
            (Optional[str], []),
            (Optional[int], [1, 2]),  # Place with existing tokens
            (Optional[list], [[1, 2]]),  # Optional list type
            (Optional[dict], [{'key': 'val'}]),  # Place with existing dict
            (Optional[float], []),  # Optional float
        ]
    )
    def test_add_tokens_to_places_none_token(self, place_type, initial_tokens):
        """Test handling None tokens (should skip)."""
        place = Place(name='place1', type=place_type, tokens=initial_tokens.copy())
        place_names_to_nodes = {'place1': place}
        tokens_to_add = {'place1': None}

        result = add_tokens(tokens_to_add, place_names_to_nodes, at_least=0, at_most=1)

        # None should be skipped, tokens unchanged
        assert place.tokens == initial_tokens
        assert len(result) == 0

    @pytest.mark.parametrize(
        "initial_tokens, new_token, place_type, expected_tokens",
        [
            ([1, 2, 3], 42, int, [1, 2, 3, 42]),  # Adding int to existing ints
            (['a', 'b'], 'c', str, ['a', 'b', 'c']),  # Adding str to existing strs
            ([1.0, 2.0], 3.5, float, [1.0, 2.0, 3.5]),  # Adding float to existing floats
            ([10], 20, int, [10, 20]),  # Single existing token
            ([], 99, int, [99]),  # Empty initial (edge case)
            ([1, 2, 3, 4, 5], 6, int, [1, 2, 3, 4, 5, 6]),  # Many existing tokens
            ([{'a': 1}], {'b': 2}, dict, [{'a': 1}, {'b': 2}]),  # Dicts
            ([[1, 2]], [3, 4], list[int], [[1, 2], [3, 4]]),  # Lists
        ]
    )
    def test_add_tokens_to_places_existing_tokens(
        self, initial_tokens, new_token, place_type, expected_tokens
    ):
        """Test adding tokens to a place that already has tokens."""
        place = Place(name='place1', type=place_type, tokens=initial_tokens.copy())
        place_names_to_nodes = {'place1': place}
        tokens_to_add = {'place1': new_token}
        result = add_tokens(tokens_to_add, place_names_to_nodes)
        assert place.tokens == expected_tokens
        assert len(result) == 1

    @pytest.mark.parametrize(
        "original_object, place_type, modify_key, modify_value, original_value",
        [
            # Nested dict
            (
                {'key': 'value', 'nested': {'inner': 42}},
                dict,
                'key',
                'modified',
                'value'
            ),
            # Dict with list values
            (
                {'items': [1, 2, 3], 'name': 'test'},
                dict,
                'name',
                'changed',
                'test'
            ),
            # List with nested dicts
            (
                [{'a': 1}, {'b': 2}, {'c': 3}],
                list[dict[str, int]],
                0,  # Modify first element
                {'a': 999},
                {'a': 1}
            ),
            # List with nested lists
            (
                [[1, 2], [3, 4], [5, 6]],
                list[list[int]],
                1,  # Modify second element
                [99, 99],
                [3, 4]
            ),
            # Complex nested structure
            (
                {'data': [{'x': [1, 2]}, {'y': [3, 4]}]},
                dict,
                'data',
                [],
                [{'x': [1, 2]}, {'y': [3, 4]}]
            ),
        ]
    )
    def test_add_tokens_to_places_complex_objects_named_for_two_arcs_are_deep_copied(
        self, original_object, place_type, modify_key, modify_value, original_value
    ):
        """Test copying complex objects with deep copy verification."""
        place1 = Place(name='place1', type=place_type, tokens=[])
        place2 = Place(name='place2', type=place_type, tokens=[])
        place_names_to_nodes = {'place1': place1, 'place2': place2}
        tokens_to_add = {'place1': original_object, 'place2': original_object}
        result = add_tokens(tokens_to_add, place_names_to_nodes)
        assert place1.tokens == [original_object]
        assert place2.tokens == [original_object]
        # Verify deep copy - modify one shouldn't affect the other
        place1.tokens[0][modify_key] = modify_value
        assert place2.tokens[0][modify_key] == original_value
        assert len(result) == 2

    @pytest.mark.parametrize(
        "model_params, modify_attr, modify_value, original_value",
        [
            # Simple Pydantic model
            ({'a': 1, 'b': 'test'}, 'a', 999, 1),
            # Different values
            ({'a': 42, 'b': 'hello'}, 'b', 'modified', 'hello'),
            # Another set
            ({'a': 100, 'b': 'world'}, 'a', 0, 100),
        ]
    )
    def test_add_tokens_to_places_pydantic_models_named_for_two_arcs_are_deep_copied(
        self, model_params, modify_attr, modify_value, original_value
    ):
        """One Pydantic model, not frozen, named for two arcs: the second gets a copy."""
        from pydantic import BaseModel

        class MyModel(BaseModel):
            a: int
            b: str

        original_model = MyModel(**model_params)
        place1 = Place(name='place1', type=MyModel, tokens=[])
        place2 = Place(name='place2', type=MyModel, tokens=[])
        place_names_to_nodes = {'place1': place1, 'place2': place2}
        tokens_to_add = {'place1': original_model, 'place2': original_model}

        result = add_tokens(tokens_to_add, place_names_to_nodes)

        assert place1.tokens == [original_model]
        assert place2.tokens == [original_model]
        # Verify deep copy - modify one shouldn't affect the other
        setattr(place1.tokens[0], modify_attr, modify_value)
        assert getattr(place2.tokens[0], modify_attr) == original_value
        assert len(result) == 2

    @pytest.mark.parametrize(
        "place_configs_and_models",
        [
            # Two places with different model instances
            [
                ('place1', {'a': 1, 'b': 'test'}),
                ('place2', {'a': 2, 'b': 'hello'})
            ],
            # Three places with different model instances
            [
                ('place1', {'a': 10, 'b': 'first'}),
                ('place2', {'a': 20, 'b': 'second'}),
                ('place3', {'a': 30, 'b': 'third'})
            ],
            # Two places with more diverse values
            [
                ('place1', {'a': 100, 'b': 'alpha'}),
                ('place2', {'a': 200, 'b': 'beta'})
            ],
        ]
    )
    def test_add_tokens_to_places_with_pydantic_models_sans_copying(
        self, place_configs_and_models
    ):
        """Different Pydantic model instances, one along each arc: none is copied."""
        from pydantic import BaseModel

        class MyModel(BaseModel):
            a: int
            b: str

        # Create different model instances for each place
        places = {}
        tokens_to_add = {}
        expected_values = {}

        for place_name, model_params in place_configs_and_models:
            model_instance = MyModel(**model_params)
            places[place_name] = Place(name=place_name, type=MyModel, tokens=[])
            tokens_to_add[place_name] = model_instance
            expected_values[place_name] = model_params

        result = add_tokens(tokens_to_add, places)

        # Verify each place has the correct token
        for place_name, expected_params in expected_values.items():
            assert len(places[place_name].tokens) == 1
            assert places[place_name].tokens[0].a == expected_params['a']
            assert places[place_name].tokens[0].b == expected_params['b']

        assert len(result) == len(place_configs_and_models)

        # Verify that modifying one place's token doesn't affect others
        first_place = list(places.keys())[0]
        places[first_place].tokens[0].a = 9999
        places[first_place].tokens[0].b = 'modified'

        # Check that other places remain unchanged
        for i, (place_name, expected_params) in enumerate(expected_values.items()):
            if i > 0:  # Skip the first place we just modified
                assert places[place_name].tokens[0].a == expected_params['a']
                assert places[place_name].tokens[0].b == expected_params['b']

    def test_add_tokens_to_places_with_empty_list_and_non_list_place_type(self):
        """Test adding an empty list to a place that expects non-list type.

        The list is unrolled but since it's empty, no tokens are added.
        """
        place = Place(name='place1', type=int, tokens=[1, 2, 3])
        place_names_to_nodes = {'place1': place}
        tokens_to_add = {'place1': []}
        result = add_tokens(tokens_to_add, place_names_to_nodes, at_least=0, at_most="any")
        assert place.tokens == [1, 2, 3]
        assert result == {'place1': place}  # In a sense we did "add" but no change occurred.

