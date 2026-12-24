"""A ``None`` a transition function gives along an output arc. Along an arc that
may carry none it is no token; along one that must carry a token it is a value like
any other, one token where its place admits ``None`` (``NetCheck.admits_none``,
``NetCheck.none_is_a_token_along``), and there the transition function's return
annotation says whether it means one. A list always means these tokens. Seeding,
writes from outside and what a transition function is handed are as before."""

import asyncio
import functools
from typing import Annotated, Any, Literal, Optional, Union

import pytest

from petritype import (
    Arcs,
    Extend,
    Net,
    NetOperations,
    Place,
    Placement,
    Placements,
    Results,
    RunContext,
    Runner,
    Transition,
    TransitionFailedError,
)
from petritype.core.net_components import NetCheck
from petritype.core.type_comparisons import CompareTypes
from petritype.runtime import ExecutionMode
from firing_helpers import fire_and_land

HOW = ["execute_net", "sequential", "concurrent"]

type MaybeInt = int | None
type Row = list[int]
type Tagged = Annotated[Optional[int], "tag"]

# Types that admit None, as Python understands types, and types that do not.
ADMIT_NONE = [
    pytest.param(type(None), id="NoneType"),
    pytest.param(Optional[int], id="Optional"),
    pytest.param(int | None, id="a union with None"),
    pytest.param(Union[int, str, None], id="a wider union with None"),
    pytest.param(Any, id="Any"),
    pytest.param(object, id="object"),
    pytest.param(Literal[None], id="Literal None"),
    pytest.param(Literal[1, None], id="a Literal with None"),
    pytest.param(MaybeInt, id="an alias of an Optional"),
    pytest.param(Annotated[Optional[int], "m"], id="an annotated Optional"),
    pytest.param(Optional[Annotated[int, "m"]], id="an Optional of an annotated type"),
    pytest.param(Tagged, id="an alias of an annotated Optional"),
    pytest.param(int | MaybeInt, id="a union with an alias of an Optional"),
    pytest.param(Annotated[Any, "m"], id="an annotated Any"),
    pytest.param(Optional[Row], id="an Optional of an alias of a list"),
]
EXCLUDE_NONE = [
    pytest.param(int, id="a plain type"),
    pytest.param(str, id="str"),
    pytest.param(list[int], id="a list"),
    pytest.param(list[Optional[int]], id="a list of Optionals"),
    pytest.param(Row, id="an alias of a list"),
    pytest.param(Literal[1], id="a Literal without None"),
    pytest.param(Annotated[int, "m"], id="an annotated type"),
    pytest.param(int | str, id="a union without None"),
    pytest.param(tuple[None], id="a tuple of None"),
    pytest.param(dict[str, None], id="a dict of None"),
]


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


def annotated(function, returns: Any):
    """``function`` with its return annotated ``returns``."""
    function.__annotations__ = {**function.__annotations__, "return": returns}
    return function


def poll(value: Any, place_type: Any, returns: Any = None, **declared) -> Net:
    """``In -Poll-> Readings``: ``Poll`` gives ``value`` along ``reading``, by name
    where it is a ``Results`` and by type otherwise, its return annotated
    ``returns`` unless that is ``None``; ``reading`` declares ``declared``."""
    def function(x: int):
        return value

    if returns is not None:
        annotated(function, returns)
    return NetOperations.build([
        Place("In", int, [1]),
        Place("Readings", place_type),
        Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("reading", "Readings", **declared)]),
    ])


async def fire(net: Net, how: str = "execute_net") -> None:
    if how == "execute_net":
        await fire_and_land(net, times=1)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)), stop_after_n_firings=1)


def fails_as_it_lands(net: Net, said: str, how: str = "execute_net") -> str:
    """Fire ``net``: the firing fails as it lands, nothing lands and the token it
    took is back; what it met, which holds ``said``."""
    before = {place.name: tokens(net, place.name) for place in net.places}
    with pytest.raises(TransitionFailedError) as failed:
        asyncio.run(fire(net, how))
    assert "as it landed" in str(failed.value)
    message = str(failed.value.__cause__)
    assert said in message
    assert {place.name: tokens(net, place.name) for place in net.places} == before
    return message


def refused(build) -> str:
    with pytest.raises(TypeError) as refusal:
        build()
    return str(refusal.value)


# --- 1: whether a place admits None ----------------------------------------------------------


class TestWhetherATypeAdmitsNone:

    @pytest.mark.parametrize("type_", [None, *ADMIT_NONE])
    def test_a_type_that_admits_none(self, type_):
        assert NetCheck.admits_none(type_)
        assert CompareTypes.between_value_and_type(None, type_), "as the check of a token has it"

    @pytest.mark.parametrize("type_", EXCLUDE_NONE)
    def test_a_type_that_does_not(self, type_):
        assert not NetCheck.admits_none(type_)
        assert not CompareTypes.between_value_and_type(None, type_), "as the check of a token has it"

    @pytest.mark.parametrize("place_type", [*ADMIT_NONE, *EXCLUDE_NONE])
    def test_landing_and_the_build_check_ask_it(self, place_type):
        """A ``None`` given by name along an arc of one lands as a token exactly
        where the place admits ``None``; a transition function with no return
        annotation is refused exactly there."""
        net = poll(Results(reading=None), place_type, returns=Results)
        if NetCheck.admits_none(place_type):
            asyncio.run(fire(net))
            assert tokens(net, "Readings") == [None]
            assert "a forgotten return could not be told from a None token" in refused(
                lambda: poll(Results(reading=None), place_type)
            )
        else:
            fails_as_it_lands(net, "this firing produced 0 along it")
            poll(Results(reading=None), place_type)


# --- 2: the arc's least decides what a bare None means ---------------------------------------


MUST_CARRY = [
    pytest.param({}, id="an arc that declares nothing"),
    pytest.param({"count": 1}, id="a count of 1"),
    pytest.param({"at_least": 1, "at_most": 1}, id="a range of 1 to 1"),
]
MAY_CARRY_NONE = [
    pytest.param({"at_least": 0, "at_most": 1}, id="a range of 0 to 1"),
    pytest.param({"at_least": 0, "at_most": "any"}, id="a range of 0 to any"),
]


class TestABareNone:

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("place_type", [Optional[float], Any], ids=["Optional", "Any"])
    @pytest.mark.parametrize("declared", MUST_CARRY)
    @pytest.mark.parametrize("value, returns", [(None, Optional[float]), (Results(reading=None), Results)],
                             ids=["by type", "by name"])
    def test_along_an_arc_that_must_carry_a_token_is_one_where_its_place_admits_none(
        self, how, place_type, declared, value, returns,
    ):
        net = poll(value, place_type, returns=returns, **declared)
        asyncio.run(fire(net, how))
        assert tokens(net, "Readings") == [None] and tokens(net, "In") == []

    @pytest.mark.parametrize("place_type", [Optional[float], Any, float], ids=["Optional", "Any", "a plain type"])
    @pytest.mark.parametrize("declared", MAY_CARRY_NONE)
    @pytest.mark.parametrize("value, returns", [(None, Any), (Results(reading=None), Results)],
                             ids=["by type", "by name"])
    def test_along_an_arc_that_may_carry_none_is_no_token(self, place_type, declared, value, returns):
        net = poll(value, place_type, returns=returns, **declared)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [] and tokens(net, "In") == []

    @pytest.mark.parametrize("declared", MUST_CARRY)
    @pytest.mark.parametrize("value, returns", [(None, float), (Results(reading=None), Results)],
                             ids=["by type", "by name"])
    def test_along_an_arc_that_must_carry_a_token_into_a_place_that_does_not_admit_none_fails_as_before(
        self, declared, value, returns,
    ):
        fails_as_it_lands(poll(value, float, returns=returns, **declared), "this firing produced 0 along it")

    def test_by_name_along_two_arcs(self):
        def function(x: int) -> Results:
            return Results(one=None, maybe=None, count=x)

        net = NetOperations.build([
            Place("In", int, [1]), Place("One", Optional[int]), Place("Maybe", Optional[int]), Place("Count", int),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[
                Arcs.output("one", "One"), Arcs.output("maybe", "Maybe", at_least=0, at_most=1),
                Arcs.output("count", "Count"),
            ]),
        ])
        asyncio.run(fire(net))
        assert (tokens(net, "One"), tokens(net, "Maybe"), tokens(net, "Count")) == ([None], [], [1])

    def test_by_type_with_two_arcs_lands_where_it_is_one_token(self):
        def function(x: int) -> Optional[int] | str:
            return None

        net = NetOperations.build([
            Place("In", int, [1]), Place("Readings", Optional[int]), Place("Notes", Optional[str]),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[
                Arcs.output("reading", "Readings"), Arcs.output("note", "Notes", at_least=0, at_most=1),
            ]),
        ])
        asyncio.run(fire(net))
        assert (tokens(net, "Readings"), tokens(net, "Notes")) == ([None], [])

    @pytest.mark.parametrize("how", HOW)
    def test_by_type_where_it_is_one_token_along_two_arcs_fails_the_firing(self, how):
        def function(x: int) -> Any:
            return None

        net = NetOperations.build([
            Place("In", int, [1]), Place("A", Optional[int]), Place("B", Any),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[
                Arcs.output("a", "A"), Arcs.output("b", "B"),
            ]),
        ])
        fails_as_it_lands(
            net, "the result of transition 'Poll', of type NoneType, fits more than one of its output arcs, "
                 "output arc 'a' to place 'A', output arc 'b' to place 'B'; a result given by type goes along "
                 "exactly one", how,
        )


# --- 3: a list always means these tokens -------------------------------------------------------


class TestAList:

    @pytest.mark.parametrize("place_type", [Optional[float], Any], ids=["Optional", "Any"])
    @pytest.mark.parametrize("declared", [*MUST_CARRY, *MAY_CARRY_NONE])
    @pytest.mark.parametrize("by", ["type", "name"])
    def test_of_none_gives_one_none_token_along_any_arc_that_allows_one(self, place_type, declared, by):
        net = poll([None] if by == "type" else Results(reading=[None]), place_type, returns=Any, **declared)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [None]

    @pytest.mark.parametrize("by", ["type", "name"])
    def test_that_is_empty_gives_none(self, by):
        net = poll([] if by == "type" else Results(reading=[]), Optional[float], returns=Any, at_least=0, at_most=1)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == []

    @pytest.mark.parametrize("place_type", [Optional[list[int]], Optional[Row]], ids=["Optional", "an alias"])
    def test_at_a_place_of_optional_lists_a_list_of_none_is_a_list_and_a_bare_none_the_none_token(self, place_type):
        """There ``[None]`` is one list token, which does not fit, so a transition
        function gives a ``None`` token by a bare ``None`` along an arc that must
        carry a token, and along one that may carry none cannot give one."""
        net = poll(Results(reading=None), place_type, returns=Results)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [None]
        fails_as_it_lands(poll(Results(reading=[None]), place_type, returns=Results), "Expected token to be of type")
        net = poll(Results(reading=None), place_type, returns=Results, at_least=0, at_most=1)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == []
        fails_as_it_lands(
            poll(Results(reading=[None]), place_type, returns=Results, at_least=0, at_most=1),
            "Expected token to be of type",
        )


# --- 4: the transition function says that it means it -----------------------------------------


class TestTheTransitionFunctionSaysItMeansIt:

    @pytest.mark.parametrize("place_type", [Optional[float], Any, object, MaybeInt],
                             ids=["Optional", "Any", "object", "an alias of an Optional"])
    @pytest.mark.parametrize("declared", MUST_CARRY)
    def test_a_transition_function_with_no_return_annotation_is_refused_when_built(self, place_type, declared):
        message = refused(lambda: poll(None, place_type, **declared))
        assert message.startswith("transition 'Poll': output arc 'reading' to 'Readings' must carry a token, ")

    def test_the_refusal_says_why_and_what_to_write(self):
        assert refused(lambda: poll(None, Optional[float])) == (
            "transition 'Poll': output arc 'reading' to 'Readings' must carry a token, 1 for each firing, and its "
            f"place's type, {Optional[float]}, admits None, so a None its transition function returns is that token; "
            "the function has no return annotation, and without one a forgotten return could not be told from a None "
            "token. Annotate the function's return: Optional[T] where None is the token, T where the function never "
            "gives None, or Results to give its tokens by arc name"
        )

    def test_with_two_output_arcs_the_refusal_names_the_one(self):
        def function(x: int):
            return Results(count=x, reading=None)

        message = refused(lambda: NetOperations.build([
            Place("In", int, [1]), Place("Counts", int), Place("Readings", Any),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[
                Arcs.output("count", "Counts"), Arcs.output("reading", "Readings", count=1),
            ]),
        ]))
        assert message.startswith("transition 'Poll': output arc 'reading' to 'Readings' must carry a token, 1 for")

    def test_a_transition_function_whose_annotations_cannot_be_read_is_refused_too(self):
        def read(scale: int, x: int) -> Optional[float]:
            return None

        message = refused(lambda: NetOperations.build([
            Place("In", int, [1]), Place("Readings", Optional[float]),
            Transition("Poll", functools.partial(read, 2), inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("reading", "Readings")]),
        ]))
        assert "the function has no return annotation" in message

    @pytest.mark.parametrize("place_type, declared", [
        (Optional[float], {"at_least": 0, "at_most": 1}),
        (Any, {"at_least": 0, "at_most": "any"}),
        (float, {}),
    ], ids=["an arc that may carry none", "an arc of any number from 0", "a place that does not admit None"])
    def test_a_transition_function_with_no_return_annotation_builds_where_none_is_no_token(self, place_type, declared):
        poll(None, place_type, **declared)

    def test_a_transition_with_a_placement_function_is_left_out(self):
        """Each pair of the ``Placement`` the function answers is one token, ``None``
        included, so the transition function needs no annotation; ``None`` lands as
        the token."""
        net = NetOperations.build([
            Place("In", int, [1]), Place("Readings", Optional[float]),
            Transition("Poll", lambda x: None, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("reading", "Readings")],
                       placement_function=Placements.function(
                           lambda result: Placement([("reading", result)]), name="to_readings")),
        ])
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [None]

    @pytest.mark.parametrize("returns", [Optional[float], float | None, None, Any],
                             ids=["Optional", "a union with None", "None", "Any"])
    @pytest.mark.parametrize("place_type", [Optional[float], Any], ids=["Optional", "Any"])
    def test_an_annotation_that_admits_none_lands_it_as_the_token(self, returns, place_type):
        def function(x: int):
            return None

        function.__annotations__ = {"x": int, "return": returns}
        net = NetOperations.build([
            Place("In", int, [1]), Place("Readings", place_type),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("reading", "Readings")]),
        ])
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [None]

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("place_type", [Optional[float], Any], ids=["Optional", "Any"])
    def test_an_annotation_that_excludes_none_fails_the_firing_that_returns_it(self, how, place_type):
        message = fails_as_it_lands(poll(None, place_type, returns=float), "", how)
        assert message == (
            "the transition function of transition 'Poll' returned None against its own return annotation, float, which "
            "does not admit None; a function that reaches no return statement returns None too. Return what the "
            "annotation says, or annotate the return to admit None, Optional[T], where None is the token"
        )
        net = poll(2.5, place_type, returns=float)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [2.5]

    @pytest.mark.parametrize("place_type", [Optional[float], Any], ids=["Optional", "Any"])
    def test_a_transition_function_that_gives_results_names_none_and_fails_on_a_bare_none(self, place_type):
        message = fails_as_it_lands(poll(None, place_type, returns=Results), "")
        assert message.startswith("the transition function of transition 'Poll' returned None against its own return "
                                  "annotation, Results, which does not admit None;")
        assert message.endswith("Return what the annotation says, or give None as the token by arc name, "
                                "Results(arc=None)")
        net = poll(Results(reading=None), place_type, returns=Results)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [None]

    def test_by_name_along_two_arcs_each_none_lands_by_its_own_arc(self):
        def function(x: int) -> Results:
            return Results(a=None, b=None)

        net = NetOperations.build([
            Place("In", int, [1]), Place("A", Optional[int]), Place("B", Any),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[
                Arcs.output("a", "A"), Arcs.output("b", "B", at_least=0, at_most=1),
            ]),
        ])
        asyncio.run(fire(net))
        assert (tokens(net, "A"), tokens(net, "B")) == ([None], [])


# --- 5: the build checks follow ----------------------------------------------------------------


class TestTheBuildChecks:

    @pytest.mark.parametrize("place_type", [Optional[int], Any, MaybeInt],
                             ids=["Optional", "Any", "an alias of an Optional"])
    @pytest.mark.parametrize("declared", MUST_CARRY)
    def test_optional_fits_an_arc_of_exactly_one_into_a_place_that_admits_none(self, place_type, declared):
        for value in (None, 4):
            net = poll(value, place_type, returns=Optional[int], **declared)
            asyncio.run(fire(net))
            assert tokens(net, "Readings") == [value]

    def test_optional_into_a_place_that_does_not_admit_none_still_needs_a_range_of_none_to_one(self):
        assert refused(lambda: poll(None, int, returns=Optional[int])).endswith(
            "none or one token, which declares 1. None along an arc of exactly 1 is a token only where its place "
            "admits None, and int does not. Declare at_least=0, at_most=1 on the arc"
        )
        net = poll(None, int, returns=Optional[int], at_least=0, at_most=1)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == []

    @pytest.mark.parametrize("place_type, spelt", [
        (int, "int"), (list[int], "list[int]"), (Row, "Row"), (Literal[1], "typing.Literal[1]"),
    ], ids=["a plain type", "a list", "an alias of a list", "a Literal without None"])
    @pytest.mark.parametrize("declared", MUST_CARRY)
    def test_a_transition_function_annotated_none_along_an_arc_that_must_carry_a_token_it_cannot_take_is_refused_when_built(
        self, place_type, spelt, declared,
    ):
        """A transition function annotated ``-> None`` gives ``None`` alone, which is
        no token at a place that does not admit ``None``, so an arc there that must
        carry a token would fail every firing: refused when the net is built, saying
        what to do."""
        message = refused(lambda: poll(None, place_type, returns=type(None), **declared))
        assert message == (
            "transition 'Poll': its transition function's return annotation is None, but output arc 'reading' to "
            f"'Readings' must carry a token, {Arcs.count_words(Arcs.output('reading', 'Readings', **declared))} for "
            f"each firing, and its place's type, {spelt}, does not admit None, so every firing would fail as it lands. "
            "Annotate the function's return with what it gives, or declare at_least=0, at_most=1 on the arc if a "
            "firing may give no token along it"
        )

    @pytest.mark.parametrize("declared, said, remedy", [
        ({"count": 3}, "3", "at_least=0, at_most=3"),
        ({"at_least": 2, "at_most": "any"}, "2..any", 'at_least=0, at_most="any"'),
        ({"count": Arcs.as_many_as("x")}, "as many as x", "at_least=0, at_most=Arcs.as_many_as('x')"),
        ({"passes_on": "x"}, "as many as x", "at_least=0"),
    ], ids=["a count", "a range", "as many as an arc took", "passing on"])
    def test_the_refusal_keeps_the_arcs_most(self, declared, said, remedy):
        def function(x: int) -> None:
            return None

        message = refused(lambda: NetOperations.build([
            Place("In", int, [1]), Place("Readings", int),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("reading", "Readings", **declared)]),
        ]))
        assert f"must carry a token, {said} for each firing" in message
        assert message.endswith(f"or declare {remedy} on the arc if a firing may give no token along it")

    @pytest.mark.parametrize("place_type", [Optional[int], Any, MaybeInt], ids=["Optional", "Any", "an alias"])
    @pytest.mark.parametrize("declared", MUST_CARRY)
    def test_a_transition_function_annotated_none_builds_where_none_is_the_token(self, place_type, declared):
        net = poll(None, place_type, returns=type(None), **declared)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [None]

    @pytest.mark.parametrize("place_type", [int, Optional[int]], ids=["a plain type", "Optional"])
    @pytest.mark.parametrize("declared", MAY_CARRY_NONE)
    def test_a_transition_function_annotated_none_builds_along_arcs_that_may_carry_none(self, place_type, declared):
        net = poll(None, place_type, returns=type(None), **declared)
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [] and tokens(net, "In") == []

    def test_a_transition_function_annotated_none_with_a_placement_function_is_left_to_it(self):
        def function(x: int) -> None:
            return None

        net = NetOperations.build([
            Place("In", int, [1]), Place("Readings", int),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("reading", "Readings")],
                       placement_function=Placements.function(
                           lambda result: Placement([("reading", 7)]), name="seven")),
        ])
        asyncio.run(fire(net))
        assert tokens(net, "Readings") == [7]

    def test_a_none_that_would_be_a_token_along_two_arcs_is_refused_when_built(self):
        def function(x: int) -> int | str | None:
            return None

        with pytest.raises(TypeError) as refusal:
            NetOperations.build([
                Place("In", int, [1]), Place("A", Optional[int]), Place("B", Optional[str]),
                Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[
                    Arcs.output("a", "A"), Arcs.output("b", "B"),
                ]),
            ])
        assert str(refusal.value) == (
            "transition 'Poll' returns None by type, which fits more than one of its output arcs, output arc 'a' "
            "to place 'A', output arc 'b' to place 'B'; a result given by type goes along exactly one. Name the "
            "arcs it goes along with Results(arc=value, ...)"
        )

    def test_a_none_that_is_a_token_along_one_arc_builds(self):
        def function(x: int) -> int | str | None:
            return None

        NetOperations.build([
            Place("In", int, [1]), Place("A", Optional[int]), Place("B", Optional[str]),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[
                Arcs.output("a", "A"), Arcs.output("b", "B", at_least=0, at_most=1),
            ]),
        ])


# --- 6: unchanged ------------------------------------------------------------------------------


class TestUnchanged:

    def test_a_place_is_seeded_and_written_with_none_where_its_type_admits_it(self):
        net = NetOperations.build([Place("Readings", Optional[float], [None])], exposed=True)
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Extend("Readings", [None]))
        Runner.drain_inbox(ctx)
        assert tokens(net, "Readings") == [None, None]

    def test_a_none_token_is_handed_to_a_transition_function_as_none(self):
        def check(reading: Optional[float]) -> bool:
            return reading is None

        net = NetOperations.build([
            Place("Readings", Optional[float], [None]), Place("Missing", bool),
            Transition("Check", check, inputs=[Arcs.take("reading", "Readings")],
                       outputs=[Arcs.output("missing", "Missing")]),
        ])
        asyncio.run(fire(net))
        assert tokens(net, "Missing") == [True]

    @pytest.mark.parametrize("place_type", [Optional[float], Any], ids=["Optional", "Any"])
    def test_a_whole_none_from_a_transition_function_none_of_whose_arcs_must_carry_a_token_gives_none(self, place_type):
        def function(x: int):
            return None

        net = NetOperations.build([
            Place("In", int, [1]), Place("A", place_type), Place("B", place_type),
            Transition("Poll", function, inputs=[Arcs.take("x", "In")], outputs=[
                Arcs.output("a", "A", at_least=0, at_most=1), Arcs.output("b", "B", at_least=0, at_most="any"),
            ]),
        ])
        asyncio.run(fire(net))
        assert (tokens(net, "In"), tokens(net, "A"), tokens(net, "B")) == ([], [], [])
