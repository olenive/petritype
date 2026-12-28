"""Several lists along one output arc into a place of lists: the number the arc
declares says how a list along it is read. Along an arc of exactly 1 or 0 to 1 the
value is the token, or absent; along any other, a list of tokens, each of them a
list, and ``[]`` none. Checked when the net is built where the transition
function's annotation tells, and as each firing lands."""

import asyncio
from typing import Any, Optional

import pytest

from petritype import Arcs, Net, NetOperations, OutputArc, PassOn, Place, Results, Transition, TransitionFailedError
from petritype.core.net_components import NetCheck

from firing_helpers import fire_and_land

type Row = list[int]
type Rows = list[list[int]]


def a_function(value: Any, by: str, annotation: Any = None):
    """A transition function handed ``parcels``, a list of ids, that gives
    ``value`` along ``batches``, by arc name (``Results``) or by type, its
    return annotated ``annotation`` where given."""
    def function(parcels):
        return Results(batches=value) if by == "name" else value

    function.__annotations__ = {"parcels": list[int]}
    if annotation is not None:
        function.__annotations__["return"] = annotation
    return function


def packed(function, *others: tuple[str, Any, dict], batches: Any = list[int], **declared) -> Net:
    """``Parcels -Pack-> Batches``: ``parcels`` takes the three ids of ``Parcels``
    and ``batches``, declaring ``declared``, goes to ``Batches``, a place of lists of
    ids unless ``batches`` types it; each of ``others``, a name, a type and what its
    arc declares, is one more output place and arc, the arc named in lower case."""
    return NetOperations.build([
        Place("Parcels", int, [1, 2, 3]),
        Place("Batches", batches),
        *(Place(name, kind) for name, kind, _ in others),
        Transition("Pack", function, inputs=[Arcs.take("parcels", "Parcels", list_of=3)], outputs=[
            Arcs.output("batches", "Batches", **declared),
            *(Arcs.output(name.lower(), name, **declares) for name, _, declares in others),
        ]),
    ])


def fire(net: Net) -> None:
    asyncio.run(fire_and_land(net))


def fails_as_it_lands(net: Net) -> str:
    """Fire ``net``: the firing fails as it lands, of kind ``result``, with every
    place as it was; the message of what it met."""
    before = {place.name: (list(place.tokens), place.token_ids) for place in net.places if isinstance(place, Place)}
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert firing is not None and firing.outcome is not None
    assert not firing.outcome.landed and firing.outcome.kind == "result"
    error = firing.outcome.error
    assert isinstance(error, TransitionFailedError) and "as it landed" in str(error)
    after = {place.name: (list(place.tokens), place.token_ids) for place in net.places if isinstance(place, Place)}
    assert after == before, "nothing lands and the tokens are back"
    return str(error.__cause__)


def refused(annotation: Any, *others: tuple[str, Any, dict], batches: Any = list[int], **declared) -> str:
    with pytest.raises(TypeError) as refusal:
        packed(a_function(None, "type", annotation), *others, batches=batches, **declared)
    return str(refusal.value)


# --- What counts as an arc of at most one ---------------------------------------------------------


def took(list_of: Any) -> list:
    """An input arc ``parcels`` that takes ``list_of`` tokens, one for ``None``."""
    return [Arcs.take("parcels", "Parcels", list_of=list_of)]


class TestWhatCountsAsAtMostOne:
    """``NetCheck.at_most_one_along``: exactly 1 or 0 to 1 whatever a firing takes,
    as the Rust library counts, a number that follows an input arc read as the
    fixed number that arc takes, and one that follows a take of all as neither."""

    @pytest.mark.parametrize("declared, inputs", [
        ({}, []),
        ({"count": 1}, []),
        ({"at_least": 1, "at_most": 1}, []),
        ({"at_most": 1}, []),
        ({"at_least": 0, "at_most": 1}, []),
        ({"count": Arcs.as_many_as("parcels")}, took(None)),
        ({"count": Arcs.as_many_as("parcels")}, took(1)),
        ({"at_most": Arcs.as_many_as("parcels")}, took(1)),
        ({"at_least": 1, "at_most": Arcs.as_many_as("parcels")}, took(1)),
        ({"passes_on": "parcels"}, took(None)),
        ({"passes_on": "parcels", "at_least": 0}, took(1)),
        ({"passes_on": "parcels", "count": 1}, took(3)),
        ({"passes_on": "parcels", "at_most": 1}, took(3)),
    ], ids=[
        "nothing", "a count of 1", "1 to 1", "a most of 1", "0 to 1", "as many as a take of one",
        "as many as a take of a list of 1", "0 to as many as a take of 1", "1 to as many as a take of 1",
        "passing on a take of one", "passing on none or a take of 1", "passing on 1 of 3", "passing on 0 to 1 of 3",
    ])
    def test_exactly_1_or_0_to_1(self, declared, inputs):
        assert NetCheck.at_most_one_along(Arcs.output("out", "Out", **declared), inputs)

    @pytest.mark.parametrize("declared, inputs", [
        ({"count": 2}, []),
        ({"at_most": 2}, []),
        ({"at_least": 2, "at_most": 3}, []),
        ({"at_most": "any"}, []),
        ({"at_least": 1, "at_most": "any"}, []),
        ({"count": Arcs.as_many_as("parcels")}, took(2)),
        ({"count": Arcs.as_many_as("parcels")}, took("all")),
        ({"at_most": Arcs.as_many_as("parcels")}, took(3)),
        ({"at_most": Arcs.as_many_as("parcels")}, took("all")),
        ({"passes_on": "parcels"}, took(2)),
        ({"passes_on": "parcels"}, took("all")),
        ({"passes_on": "parcels", "at_least": 1}, took(3)),
        ({"passes_on": "parcels", "at_least": 0}, took("all")),
    ], ids=[
        "a count of 2", "a most of 2", "2 to 3", "any", "1 to any", "as many as a take of 2",
        "as many as a take of all", "0 to as many as a take of 3", "0 to as many as a take of all",
        "passing on a take of 2", "passing on a take of all", "passing on 1 to 3", "passing on none or all",
    ])
    def test_any_other_number(self, declared, inputs):
        assert not NetCheck.at_most_one_along(Arcs.output("out", "Out", **declared), inputs)


# --- The rules file's table, by arc name and by type ----------------------------------------------


TABLE = [
    pytest.param({}, [1, 2], [[1, 2]], list[int], id="exactly 1, a list: one batch"),
    pytest.param({}, [], [[]], list[int], id="exactly 1, an empty list: one empty batch"),
    pytest.param({"at_least": 0, "at_most": 1}, None, [], Optional[list[int]], id="0 to 1, None: none"),
    pytest.param({"at_least": 0, "at_most": 1}, [1], [[1]], Optional[list[int]], id="0 to 1, a list: one batch"),
    pytest.param({"count": 3}, [[1], [2, 3], []], [[1], [2, 3], []], list[list[int]], id="count 3: three batches"),
    pytest.param({"count": 3}, [[], [], []], [[], [], []], list[list[int]], id="count 3: three empty batches"),
    pytest.param({"at_least": 0, "at_most": 3}, [], [], list[list[int]], id="0 to 3, an empty list: none"),
    pytest.param({"at_least": 0, "at_most": 3}, [[]], [[]], list[list[int]], id="0 to 3: one empty batch"),
    pytest.param(
        {"count": Arcs.as_many_as("parcels")}, [[3], [], [1, 2]], [[3], [], [1, 2]], list[list[int]],
        id="as many as parcels: three batches",
    ),
    pytest.param(
        {"at_least": 1, "at_most": Arcs.as_many_as("parcels")}, [[1, 2, 3]], [[1, 2, 3]], Rows,
        id="1 to as many as parcels: one batch",
    ),
    pytest.param({"at_least": 2, "at_most": "any"}, [[1], [2], [3], []], [[1], [2], [3], []], list[Row], id="2 to any"),
]


class TestTheTable:
    """Each row of the table: what the arc declares, what the transition function
    gives along it, and the tokens put into ``Batches``, a place of ``list[int]``;
    the same by arc name and by type, with the transition function's return
    annotated and not."""

    @pytest.mark.parametrize("annotated", [True, False], ids=["annotated", "unannotated"])
    @pytest.mark.parametrize("by", ["name", "type"])
    @pytest.mark.parametrize("declared, given, tokens, annotation", TABLE)
    def test_a_row(self, declared, given, tokens, annotation, by, annotated):
        said = (Results if by == "name" else annotation) if annotated else None
        net = packed(a_function(given, by, said), **declared)
        fire(net)
        assert net.place("Batches").tokens == tokens
        assert net.place("Parcels").tokens == []


# --- By type ----------------------------------------------------------------------------------------


class TestByType:
    """A value given by type is routed as it would land along each arc: for a
    transition function whose one output arc into a place of ``list[int]`` declares
    0 to 3, ``[]`` is no token, ``[[]]`` one empty list and ``[[1], [2]]`` two
    lists. An ambiguous value is refused as before (``in-python.md`` 8)."""

    @pytest.mark.parametrize("given, tokens", [([], []), ([[]], [[]]), ([[1], [2]], [[1], [2]])],
                             ids=["[]", "[[]]", "[[1], [2]]"])
    def test_the_three_cases(self, given, tokens):
        net = packed(a_function(given, "type"), at_least=0, at_most=3)
        fire(net)
        assert net.place("Batches").tokens == tokens

    def test_an_empty_list_along_an_arc_that_must_carry_a_token_fails_its_count(self):
        message = fails_as_it_lands(packed(a_function([], "type"), count=2))
        assert message == (
            "transition 'Pack': output arc 'batches' to 'Batches' declares 2 for each firing, and this firing produced "
            "0 along it: to let it carry another number, declare a range: at_least and at_most (Arcs.output)"
        )

    def test_a_list_of_ints_goes_to_a_place_of_ints_not_along_an_arc_of_several_lists(self):
        """``[100]`` is no list of lists, so it lands only as an int; were the arc
        to the place of lists one of exactly 1, it would fit both and fail."""
        net = packed(a_function([100], "type"), ("Ids", int, {"at_least": 0, "at_most": "any"}), at_least=0, at_most=3)
        fire(net)
        assert net.place("Ids").tokens == [100] and net.place("Batches").tokens == []
        ambiguous = packed(a_function([100], "type"), ("Ids", int, {"at_least": 0, "at_most": "any"}))
        assert "fits more than one of its output arcs" in fails_as_it_lands(ambiguous)

    def test_an_empty_list_lands_where_a_list_is_one_token(self):
        net = packed(a_function([], "type"), ("Singles", list[int], {}), at_least=0, at_most=3)
        fire(net)
        assert net.place("Singles").tokens == [[]] and net.place("Batches").tokens == []

    def test_an_empty_list_where_no_list_is_one_token_lands_nowhere(self):
        net = packed(a_function([], "type"), ("Ids", int, {"at_least": 0, "at_most": "any"}), at_least=0, at_most=3)
        fire(net)
        assert net.place("Ids").tokens == [] and net.place("Batches").tokens == []

    def test_a_list_of_lists_that_fits_two_arcs_fails(self):
        net = packed(a_function([[1], [2]], "type"), ("Nested", list[list[int]], {}), at_least=0, at_most=3)
        message = fails_as_it_lands(net)
        assert message.startswith(
            "the result of transition 'Pack', of type list, fits more than one of its output arcs, output arc "
            "'batches' to place 'Batches', output arc 'nested' to place 'Nested'"
        )


# --- Checked as the firing lands ---------------------------------------------------------------------


NOT_LISTS_OF_LISTS = [
    pytest.param((1, 2), "a value of type tuple", id="a tuple"),
    pytest.param(7, "a value of type int", id="an int"),
    pytest.param([1, 2], "a list whose element at 0, of type int, is no list[int]", id="one list of ints"),
    pytest.param([[1], "a"], "a list whose element at 1, of type str, is no list[int]", id="a str among lists"),
    pytest.param([[1], ["a"]], "a list whose element at 1, of type list, is no list[int]", id="a list of strs"),
]

SEVERAL = [
    pytest.param({"count": 2}, "declares 2 for each firing", id="count"),
    pytest.param({"at_least": 0, "at_most": 3}, "declares 0..3 for each firing", id="a range"),
    pytest.param(
        {"count": Arcs.as_many_as("parcels")}, "declares as many as parcels, 3 here for each firing",
        id="as many as",
    ),
]


class TestALandingThatIsNoListOfLists:
    """Along an arc of several into a place of lists, a value that is not a list of
    lists, each of them of the place's type, fails the firing as it lands, of kind
    ``result``, in words that name the arc, the place and what the arc declares."""

    @pytest.mark.parametrize("annotated", [True, False], ids=["annotated", "unannotated"])
    @pytest.mark.parametrize("by", ["name", "type"])
    @pytest.mark.parametrize("given, gave", NOT_LISTS_OF_LISTS)
    @pytest.mark.parametrize("declared, said", SEVERAL)
    def test_it_fails_saying_how_the_arc_reads_a_list(self, declared, said, given, gave, by, annotated):
        """An annotation the transition function does not keep to is no help: the value is checked."""
        annotation = (Results if by == "name" else list[list[int]]) if annotated else None
        message = fails_as_it_lands(packed(a_function(given, by, annotation), **declared))
        assert message == (
            f"transition 'Pack': output arc 'batches' to 'Batches' {said} into a place of lists, list[int], and along "
            f"an arc that declares how many the value is a list of tokens, each of them a list[int], [] for none; the "
            f"transition function gave {gave}. Give a list of lists, or declare no number on the arc for one list as "
            f"its token (Arcs.output)"
        )

    def test_a_list_of_lists_is_still_counted(self):
        message = fails_as_it_lands(packed(a_function([[1]], "name"), count=3))
        assert message == (
            "transition 'Pack': output arc 'batches' to 'Batches' declares 3 for each firing, and this firing produced "
            "1 along it: to let it carry another number, declare a range: at_least and at_most (Arcs.output)"
        )

    def test_a_results_among_the_lists_is_never_a_token(self):
        message = fails_as_it_lands(packed(a_function([[1], Results()], "name"), count=2))
        assert message == (
            "Results() offered to place 'Batches' as a token: a Results gives a transition function's result by output "
            "arc name, and is never a token"
        )

    def test_one_list_along_an_arc_of_exactly_1_is_the_token_as_before(self):
        """``[[1, 2]]`` along an arc of 1 is one token, a list of lists, which a
        place of ``list[int]`` does not take."""
        message = fails_as_it_lands(packed(a_function([[1, 2]], "name")))
        assert message.startswith("Expected token to be of type list[int] in Batches")


class TestAPlaceOfListsThatAdmitsNone:

    def test_a_none_among_the_lists_is_a_none_token(self):
        net = packed(a_function([None, [1]], "name", Results), batches=Optional[list[int]], count=2)
        fire(net)
        assert net.place("Batches").tokens == [None, [1]]

    def test_a_bare_none_along_an_arc_that_must_carry_a_token_is_one_none_token(self):
        net = packed(a_function(None, "name", Results), batches=Optional[list[int]], at_least=1, at_most="any")
        fire(net)
        assert net.place("Batches").tokens == [None]

    def test_a_bare_none_along_an_arc_that_may_carry_none_is_no_token(self):
        net = packed(a_function(None, "name", Results), batches=Optional[list[int]], at_least=0, at_most=3)
        fire(net)
        assert net.place("Batches").tokens == []


# --- Passing on several lists ------------------------------------------------------------------------


def passing(function) -> Net:
    """``Rows -Move-> Batches``: ``rows`` takes both lists of ``Rows`` and ``batches``
    to ``Batches`` passes them on."""
    return NetOperations.build([
        Place("Rows", list[int], [[1], [2, 3]]),
        Place("Batches", list[int]),
        Transition("Move", function, inputs=[Arcs.take("rows", "Rows", list_of=2)],
                   outputs=[Arcs.output("batches", "Batches", passes_on="rows")]),
    ])


class TestPassingOnSeveralLists:
    """An arc that passes on the two lists an input arc took reads a list as its
    tokens, each passed on and keeping its id."""

    @pytest.mark.parametrize("annotation", [list[PassOn[list[int]]], None], ids=["annotated", "unannotated"])
    @pytest.mark.parametrize("by", ["name", "type"])
    def test_both_are_passed_on(self, by, annotation):
        def move(rows: list[list[int]]):
            passed = [PassOn(row) for row in rows]
            return Results(batches=passed) if by == "name" else passed

        if annotation is not None and by == "type":
            move.__annotations__["return"] = annotation
        net = passing(move)
        ids = net.place("Rows").token_ids
        fire(net)
        assert net.place("Batches").tokens == [[1], [2, 3]] and net.place("Batches").token_ids == ids

    def test_one_token_passed_on_alone_fails(self):
        def move(rows: list[list[int]]) -> Results:
            return Results(batches=PassOn(rows[0]))

        assert fails_as_it_lands(passing(move)) == (
            "transition 'Move': output arc 'batches' to 'Batches' declares as many as rows, 2 here for each firing into "
            "a place of lists, list[int], and along an arc that declares how many the value is a list of tokens, each "
            "of them a list[int], [] for none; the transition function gave a value of type PassOn. Pass on a list of "
            "tokens, [PassOn(token), ...] (Arcs.output)"
        )

    def test_one_token_passed_on_is_refused_when_the_annotation_says_so(self):
        def move(rows: list[list[int]]) -> PassOn[list[int]]:
            return PassOn(rows[0])

        with pytest.raises(TypeError) as refusal:
            passing(move)
        assert str(refusal.value) == (
            "transition 'Move' returns PassOn[list[int]] along output arc 'batches' to 'Batches', which declares as "
            "many as rows into a place of lists, list[int]: along an arc that declares how many the value is a list "
            "of tokens, each of them a list[int], and list[int] is one token, not a list of them. Annotate the return "
            "list[PassOn[list[int]]] to pass on several lists"
        )


# --- Checked when the net is built ------------------------------------------------------------------


class TestTheBuild:
    """The refusal of more than one token along an arc into a place of lists is
    gone; where the transition function's return annotation tells, it agrees
    with the arc."""

    @pytest.mark.parametrize("annotation", [None, Any, Results, list[list[int]], Rows, list[Row],
                                            Optional[list[list[int]]], list[list[int]] | Results])
    @pytest.mark.parametrize("declared", [
        {"count": 2}, {"at_least": 0, "at_most": 3}, {"at_least": 1, "at_most": "any"},
        {"count": Arcs.as_many_as("parcels")}, {"at_most": Arcs.as_many_as("parcels")},
    ], ids=["count", "a range", "1 to any", "as many as", "0 to as many as"])
    def test_several_lists_build(self, declared, annotation):
        packed(a_function(None, "type", annotation), **declared)

    @pytest.mark.parametrize("annotation, written", [(list[int], "list[int]"), (Row, "Row")])
    @pytest.mark.parametrize("declared, said", [
        ({"count": 2}, "2"),
        ({"at_least": 0, "at_most": 3}, "0..3"),
        ({"count": Arcs.as_many_as("parcels")}, "as many as parcels"),
    ], ids=["count", "a range", "as many as"])
    def test_one_list_along_an_arc_of_several_is_refused(self, declared, said, annotation, written):
        assert refused(annotation, **declared) == (
            f"transition 'Pack' returns {written} along output arc 'batches' to 'Batches', which declares {said} into "
            f"a place of lists, list[int]: along an arc that declares how many the value is a list of tokens, each "
            f"of them a list[int], and {written} is one token, not a list of them. Annotate the return "
            f"list[list[int]] for several lists, or declare no number on the arc for one list as its token"
        )

    def test_one_list_routed_to_the_arc_of_several_is_refused(self):
        """With another output arc, ``list[int]`` lands at neither, and the words
        are for the arc where it would be one list."""
        message = refused(list[int], ("Names", str, {"at_least": 0, "at_most": "any"}), count=2)
        assert message.startswith("transition 'Pack' returns list[int] along output arc 'batches' to 'Batches'")

    def test_a_place_of_lists_whose_elements_admit_a_list_takes_a_list_of_them(self):
        """``list[T]`` along such an arc is refused unless ``T`` admits a list:
        ``Any`` does."""
        packed(a_function(None, "type", list[Any]), batches=list[Any], count=2)

    def test_a_list_of_lists_of_another_type_is_refused(self):
        assert refused(list[list[str]], count=2) == (
            "Type mismatch for return arc from transition 'Pack' to place 'Batches': place type 'list[int]' does not "
            "match return type 'list[list[str]]'."
        )

    @pytest.mark.parametrize("declared", [{}, {"at_least": 0, "at_most": 1}])
    def test_a_list_of_lists_along_an_arc_of_at_most_one_is_refused_as_before(self, declared):
        message = refused(list[list[int]], **declared)
        assert "place type 'list[int]' does not match return type 'list[list[int]]'" in message

    def test_a_list_of_lists_that_fits_two_arcs_is_refused(self):
        message = refused(list[list[int]], ("Nested", list[list[int]], {}), count=2)
        assert message.startswith(
            "transition 'Pack' returns list[list[int]] by type, which fits more than one of its output arcs"
        )

    def test_every_other_check_of_an_arc_s_number_applies(self):
        def bounded(**declared) -> None:
            NetOperations.build([
                Place("Parcels", int, [1, 2, 3]),
                Place("Batches", list[int], capacity=2),
                Transition("Pack", a_function(None, "type"), inputs=[Arcs.take("parcels", "Parcels", list_of=3)],
                           outputs=[Arcs.output("batches", "Batches", **declared)]),
            ])

        with pytest.raises(ValueError, match="but its place has a capacity of 2"):
            bounded(count=3)
        with pytest.raises(ValueError, match="may carry any number of tokens, 0..any, but its place has a capacity"):
            bounded(at_least=0, at_most="any")
        bounded(count=2)
        with pytest.raises(ValueError, match="has at_least=3 above at_most=2"):
            bounded(at_least=3, at_most=2)


def test_the_disposition_of_a_list_at_a_place_of_lists_follows_the_arc():
    """``NetCheck.value_disposition_for_place``, told the arc carries several, reads
    a list at a place of lists as its tokens, and otherwise as one token."""
    arc: OutputArc = Arcs.output("batches", "Batches", count=2)
    assert not NetCheck.at_most_one_along(arc, ())
    assert NetCheck.value_disposition_for_place([[1]], Place("B", list[int]), several=True) == "batch"
    assert NetCheck.value_disposition_for_place([], Place("B", list[int]), several=True) == "nothing"
    assert NetCheck.value_disposition_for_place([[1]], Place("B", list[int])) == "token"
