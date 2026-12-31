"""Arcs declared inside their transitions: one data class per direction, made by
``Arcs``, each arc named; what one arc may declare; what a build refuses; the list
an arc declares (``list_of``) and the annotation agreeing with it; the engine reading
what an arc declares; and each arc on the wire as it is declared."""

import asyncio
from typing import Annotated, Any, Optional

import pytest
from pydantic import BaseModel, ValidationError

from petritype import (
    Arcs, AsManyAs, Filters, InputArc, Net, NetCheck, NetOperations, OutputArc, Parameter, Place, Results, Transition,
)
from petritype.runner import protocol as wire
from petritype.runner.translate import Topologies
from firing_helpers import fire_and_land

type Row = list[int]
type AnyRow = list[Any]


def one(x: int) -> int:
    return x


def every(xs: list[int]) -> int:
    return len(xs)


def net(*inputs: InputArc, function=one, outputs=(), **settings):
    return NetOperations.build([
        Place("In", int, [1, 2]),
        Place("Out", int),
        Transition("T", function, inputs=inputs, outputs=outputs),
    ], **settings)


class TestTheConstructors:

    def test_each_declares_the_definitions_fields(self):
        arc = Arcs.take("order", "Orders", filter=Filters.equal("table", 3), reaches=["Door"])
        assert (arc.name, arc.place, arc.does, arc.list_of, arc.count, arc.at_least) == (
            "order", "Orders", "take", None, None, 0,
        )
        assert arc.filter == Filters.equal("table", 3) and arc.reaches == (Arcs.reach("Door"),)
        assert Arcs.read("prices", "Prices", list_of="all").does == "read"
        assert Arcs.take("stale", "Orders", list_of="all", at_least=1).at_least == 1
        assert Arcs.read("rate", "Rate") == InputArc(name="rate", place="Rate", does="read")
        output = Arcs.output("invoice", "Invoices")
        assert (output.name, output.place) == ("invoice", "Invoices")
        assert (output.count, output.at_least, output.at_most, output.passes_on) == (None, None, None, None)
        assert output.recheck_limits_when_landing is False
        assert set(OutputArc.model_fields) == {
            "name", "place", "count", "at_least", "at_most", "passes_on", "amount", "recheck_limits_when_landing",
        }, (
            "a result is given along it by its name, as many tokens as it declares"
        )
        many = Arcs.output("left", "Staging", at_most=Arcs.as_many_as("parcels"), passes_on="parcels")
        assert (many.at_most, many.passes_on) == (AsManyAs(arc="parcels"), "parcels")

    def test_an_arc_is_data_that_does_not_change(self):
        arc = Arcs.take("x", "In")
        assert arc == InputArc(name="x", place="In") and hash(arc) == hash(InputArc(name="x", place="In"))
        with pytest.raises(ValueError):
            arc.place = "Out"  # type: ignore[misc]
        with pytest.raises(ValueError):
            OutputArc(name="out", place="Out", slot=0)  # type: ignore[call-arg]
        with pytest.raises(ValueError):
            OutputArc(name="out", place="Out", return_index=0)  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            Arcs.output("out", "Out", return_index=0)  # type: ignore[call-arg]

    def test_a_transition_keeps_its_arcs_in_order_as_tuples(self):
        inputs = [Arcs.take("b", "In"), Arcs.take("a", "In")]
        transition = Transition("T", lambda a, b: a, inputs=inputs, outputs=[Arcs.output("out", "Out")])
        assert transition.inputs == tuple(inputs) and isinstance(transition.outputs, tuple)
        with pytest.raises(TypeError, match="at most 6 positional"):
            Transition("T", one, None, None, None, None, inputs)  # type: ignore[misc]


class TestWhatOneArcMayDeclare:

    @pytest.mark.parametrize("make, match", [
        (lambda: Arcs.take("x", "In", list_of=0), "list_of=0; a list is of 1 token or more. Declare no list_of for "
                                                  "one token"),
        (lambda: Arcs.read("x", "In", list_of=-1), "list_of=-1; a list is of 1 token or more"),
        (lambda: Arcs.take("x", "In", at_least=1), "at_least=1, which goes with list_of=\"all\""),
        (lambda: Arcs.take("x", "In", list_of=1, at_least=1), "at_least=1, which goes with list_of=\"all\""),
        (lambda: Arcs.read("x", "In", list_of=2, at_least=1), "at_least=1, which goes with list_of=\"all\""),
        (lambda: InputArc(name="x", place="In", count=2), "count=2, which only an inhibitor arc declares. An arc "
                                                          "that takes or reads declares list_of=n for a list of n "
                                                          "tokens, list_of=\"all\" for every token, or neither for "
                                                          "one token"),
        (lambda: InputArc(name="x", place="In", does="read", count=1), "count=1, which only an inhibitor arc"),
        (lambda: InputArc(name="x", place="In", count="all"), "count='all', which only an inhibitor arc"),
        (lambda: Arcs.take("x", "In", list_of="all", at_least=-1), "a least is a number of tokens, 0 or more"),
        (lambda: Arcs.take("", "In"), "empty string"),
        (lambda: Arcs.output("", "Out"), "empty string"),
        (lambda: InputArc(name="x", place="In", does="teleport"), "'take', 'read' or 'inhibit'"),  # type: ignore[arg-type]
    ], ids=["list of 0", "list below 0", "least on one", "least on a list of one", "least on a weight",
            "a take's count", "a read's count of 1", "a take's count of all", "least below 0", "empty input name",
            "empty output name", "an unknown does"])
    def test_what_is_refused(self, make, match):
        with pytest.raises(ValueError, match=match):
            make()

    def test_a_weight_a_least_above_1_a_least_on_a_survey_and_a_filter_on_an_arc_of_all_are_declared(self):
        assert Arcs.take("x", "In", list_of=2).list_of == 2 and Arcs.read("x", "In", list_of=3).list_of == 3
        assert Arcs.take("x", "In", list_of="all", at_least=2).at_least == 2
        assert Arcs.read("x", "In", list_of="all", at_least=1).at_least == 1
        assert Arcs.take("x", "In", list_of="all", filter=Filters.equal("n", 1)).filter == Filters.equal("n", 1)
        assert Arcs.read("x", "In", list_of="all", at_least=2, filter=Filters.equal("n", 1)).at_least == 2

    def test_a_list_of_one_is_told_from_one_token(self):
        """``list_of=1`` is declared, and is not the arc that declares none; the arc
        weight, which whatever only counts tokens reads, is 1 for both."""
        for make in (Arcs.take, Arcs.read):
            one, listed = make("x", "In"), make("x", "In", list_of=1)
            assert (one.list_of, listed.list_of) == (None, 1) and one != listed
            assert Arcs.weight(one) == Arcs.weight(listed) == 1
            assert not NetCheck.hands_a_list(one) and NetCheck.hands_a_list(listed)
        assert Arcs.weight(Arcs.take("x", "In", list_of="all")) == "all"
        assert Arcs.weight(Arcs.inhibit("x", "In", count=3)) == 3 and Arcs.weight(Arcs.inhibit("x", "In")) == 1

    @pytest.mark.parametrize("list_of", [True, "1", 1.0, "some"])
    def test_list_of_is_a_whole_number_or_all(self, list_of):
        with pytest.raises(ValueError):
            Arcs.take("x", "In", list_of=list_of)  # type: ignore[arg-type]

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    def test_a_take_or_a_read_declares_no_count(self, make):
        with pytest.raises(TypeError, match="count"):
            make("x", "In", count=2)  # type: ignore[call-arg]

    def test_a_filter_is_a_filter(self):
        with pytest.raises(TypeError, match="is a Filter"):
            Arcs.read("x", "In", filter="n = 1")  # type: ignore[arg-type]


class TestTheBuildRefuses:

    def test_an_arc_beside_the_places_and_transitions(self):
        with pytest.raises(ValueError, match="built of places, transitions and completion criteria, not InputArc"):
            NetOperations.build([Place("In", int), Transition("T", one), Arcs.take("x", "In")])  # type: ignore[list-item]

    @pytest.mark.parametrize("direction", ["input", "output"])
    def test_a_name_given_twice_in_one_direction(self, direction):
        if direction == "input":
            make = lambda: Transition("T", one, inputs=[Arcs.take("x", "In"), Arcs.take("x", "Out")])  # noqa: E731
        else:
            make = lambda: Transition("T", one, outputs=[Arcs.output("x", "In"), Arcs.output("x", "Out")])  # noqa: E731
        with pytest.raises(ValueError, match=f"transition 'T' has two {direction} arcs named 'x'"):
            make()

    def test_one_name_in_each_direction_is_two_arcs(self):
        built = net(Arcs.take("x", "In"), outputs=[Arcs.output("x", "Out")])
        asyncio.run(fire_and_land(built))
        assert built.place("Out").tokens == [1]

    def test_an_input_named_as_a_net_parameter(self):
        def function(x: int, rate: int) -> int:
            return x * rate

        with pytest.raises(ValueError, match="input arc 'rate' of transition 'T' is named as the net parameter"):
            net(Arcs.take("x", "In"), Arcs.take("rate", "In"), function=function, params={"rate": 2})
        built = net(Arcs.take("x", "In"), function=function, params={"rate": 2}, outputs=[Arcs.output("out", "Out")])
        asyncio.run(fire_and_land(built))
        assert built.place("Out").tokens == [2], "a parameter no arc is named after is handed over as before"


class TestListOfIsDeclared:

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    def test_one_token_annotated_as_a_list_is_refused(self, make):
        with pytest.raises(TypeError, match="annotated list\\[int\\], a list of the place's tokens, but the arc "
                                            "declares no list_of, so it hands the transition function one token. "
                                            "Declare list_of=n for a list of n tokens or list_of=\"all\" for every "
                                            "token"):
            net(make("xs", "In"), function=every)

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    @pytest.mark.parametrize("list_of, handed", [
        ("all", "every token of the place, possibly none"), (1, "a list of 1 token of the place"),
        (2, "a list of 2 tokens of the place"),
    ])
    def test_a_list_annotated_as_one_token_is_refused(self, make, list_of, handed):
        def function(xs: int) -> int:
            return xs

        with pytest.raises(TypeError, match="must be annotated list\\[int\\], since the arc is declared to hand the "
                                            f"transition function {handed}; it has int"):
            net(make("xs", "In", list_of=list_of), function=function)

    @pytest.mark.parametrize("list_of", ["all", 1])
    def test_a_list_unannotated_is_refused(self, list_of):
        with pytest.raises(TypeError, match="it has no annotation"):
            net(Arcs.take("xs", "In", list_of=list_of, **({"at_least": 1} if list_of == "all" else {})),
                function=lambda xs: 0)

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    def test_a_list_of_one_hands_the_transition_function_a_list(self, make):
        """A declared 1 hands a list of the one token, the oldest; the arc that
        declares none hands the token itself."""
        seen = []

        def look_at_a_list(xs: list[int]) -> int:
            seen.append(xs)
            return 0

        def look_at_one(x: int) -> int:
            seen.append(x)
            return 0

        asyncio.run(fire_and_land(net(make("xs", "In", list_of=1), function=look_at_a_list,
                                      outputs=[Arcs.output("out", "Out")])))
        asyncio.run(fire_and_land(net(make("x", "In"), function=look_at_one, outputs=[Arcs.output("out", "Out")])))
        assert seen == [[1], 1]

    def test_list_of_and_not_the_annotation_says_how_many(self):
        """An unannotated argument of an arc that declares no list_of is handed one
        token, and one annotated ``list[int]`` of list_of "all" every token: the
        annotation only agrees."""
        seen = []

        def look(x) -> int:
            seen.append(x)
            return 0

        asyncio.run(fire_and_land(net(Arcs.take("x", "In"), function=look, outputs=[Arcs.output("out", "Out")])))
        built = net(Arcs.take("xs", "In", list_of="all", at_least=1), function=every, outputs=[Arcs.output("out", "Out")])
        asyncio.run(fire_and_land(built))
        assert seen == [1] and built.place("Out").tokens == [2]

    def test_a_place_of_lists_hands_one_list_for_an_arc_that_declares_no_list_of(self):
        def function(row: list[int]) -> int:
            return sum(row)

        built = NetOperations.build([
            Place("Rows", list[int], [[1, 2], [3]]),
            Place("Sums", int),
            Transition("Sum", function, inputs=[Arcs.take("row", "Rows")], outputs=[Arcs.output("sum", "Sums")]),
        ])
        asyncio.run(fire_and_land(built))
        assert built.place("Sums").tokens == [3]

    def test_a_place_of_lists_hands_a_list_of_one_list_for_a_list_of_one(self):
        seen = []

        def function(rows: list[list[int]]) -> int:
            seen.append(rows)
            return len(rows)

        built = NetOperations.build([
            Place("Rows", list[int], [[1, 2], [3]]),
            Place("Sums", int),
            Transition("Sum", function, inputs=[Arcs.take("rows", "Rows", list_of=1)], outputs=[Arcs.output("sum", "Sums")]),
        ])
        asyncio.run(fire_and_land(built))
        assert seen == [[[1, 2]]] and built.place("Sums").tokens == [1]

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    def test_one_token_of_a_place_of_lists_annotated_as_an_element_is_refused(self, make):
        """One token of a place of ``list[int]`` is a list, so an argument annotated
        ``int`` is refused, whether the arc takes or reads; the place's type and
        ``Any`` are not."""
        def element(row: int) -> int:
            return row

        def anything(row: Any) -> int:
            return 0

        def whole(row: list[int]) -> int:
            return 0

        def rows(arc: InputArc, function) -> Net:
            return NetOperations.build([
                Place("Rows", list[int], [[5, 6]]),
                Place("Sums", int),
                Transition("Sum", function, inputs=[arc], outputs=[Arcs.output("sum", "Sums")]),
            ])

        with pytest.raises(TypeError, match="input arc 'row' from place 'Rows' to transition 'Sum': argument 'row' must "
                                            "be annotated list\\[int\\], the place's type, since the arc hands the "
                                            "transition function one token; it has int"):
            rows(make("row", "Rows"), element)
        rows(make("row", "Rows"), anything)
        rows(make("row", "Rows"), whole)

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    def test_a_list_from_a_place_of_lists_annotated_as_a_list_of_elements_is_refused(self, make):
        def flat(rows: list[int]) -> int:
            return 0

        with pytest.raises(TypeError, match="must be annotated list\\[list\\[int\\]\\], since the arc is declared to "
                                            "hand the transition function a list of 1 token"):
            NetOperations.build([
                Place("Rows", list[int], [[5, 6]]),
                Place("Sums", int),
                Transition("Sum", flat, inputs=[make("rows", "Rows", list_of=1)], outputs=[Arcs.output("sum", "Sums")]),
            ])

    @staticmethod
    def handed(place_type: Any, annotation: Any, arc: InputArc) -> list:
        """What a transition function annotated ``annotation`` for ``arc`` from
        ``Rows``, a place of ``place_type`` holding ``[5, 6]`` and ``[7]``, is handed
        as it fires once."""
        seen = []

        def function(rows) -> int:
            seen.append(rows)
            return 0

        function.__annotations__ = {"rows": annotation, "return": int}
        built = NetOperations.build([
            Place("Rows", place_type, [[5, 6], [7]]),
            Place("Sums", int),
            Transition("Sum", function, inputs=[arc], outputs=[Arcs.output("sum", "Sums")]),
        ])
        asyncio.run(fire_and_land(built))
        return seen

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    @pytest.mark.parametrize("place_type, annotation", [
        (list[Any], list[Any]),
        (AnyRow, list[Any]),
        (AnyRow, AnyRow),
        (Optional[list[Any]], Optional[list[Any]]),
    ], ids=["list of any", "an alias, as its value", "an alias, by name", "optional"])
    def test_one_token_of_a_place_of_lists_annotated_as_the_place_s_type_is_one_list(
        self, make, place_type, annotation,
    ):
        """One token of a place of lists is a list, so the place's type is that
        token where it also reads as a list of tokens, ``list[Any]`` say, its
        wrapping looked through."""
        assert self.handed(place_type, annotation, make("rows", "Rows")) == [[5, 6]]

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    def test_one_token_of_a_place_of_any_annotated_as_a_list_of_any_is_refused_as_before(self, make):
        """A place of ``Any`` holds no lists, so ``list[Any]`` there is a list of its tokens."""
        with pytest.raises(TypeError, match="argument 'rows' is annotated list\\[typing.Any\\], a list of the "
                                            "place's tokens, but the arc declares no list_of"):
            self.handed(Any, list[Any], make("rows", "Rows"))

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    @pytest.mark.parametrize("place_type, annotation", [
        (list[Any], list[list[Any]]),
        (Row, list[Row]),
        (Row, list[list[int]]),
        (Optional[list[int]], list[Optional[list[int]]]),
    ], ids=["list of any", "an alias, by name", "an alias, as its value", "optional"])
    def test_a_list_of_two_from_a_place_of_lists_is_a_list_of_two_lists(self, make, place_type, annotation):
        assert self.handed(place_type, annotation, make("rows", "Rows", list_of=2)) == [[[5, 6], [7]]]


class TestAnAnnotatedPlace:
    """A transition function's annotations are read with ``Annotated`` stripped,
    so an argument agrees with a place of ``Annotated[T, ...]`` by ``T``, the
    type it wraps."""

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    @pytest.mark.parametrize("list_of, annotation, handed", [
        (None, int, 1),
        (None, Annotated[int, "count"], 1),
        (2, list[int], [1, 2]),
    ], ids=["one token", "one token, annotated alike", "a list of two"])
    def test_an_argument_agrees_by_the_type_it_wraps(self, make, list_of, annotation, handed):
        seen = []

        def function(x) -> int:
            seen.append(x)
            return 0

        function.__annotations__ = {"x": annotation, "return": int}
        built = NetOperations.build([
            Place("In", Annotated[int, "count"], [1, 2]), Place("Out", int),
            Transition("T", function, inputs=[make("x", "In", list_of=list_of)], outputs=[Arcs.output("out", "Out")]),
        ])
        asyncio.run(fire_and_land(built))
        assert seen == [handed]

    @pytest.mark.parametrize("make", [Arcs.take, Arcs.read])
    def test_an_argument_of_another_type_is_refused(self, make):
        def function(x: str) -> int:
            return 0

        with pytest.raises(TypeError, match="argument 'x' must be annotated typing.Annotated\\[int, 'count'\\], the "
                                            "place's type, since the arc hands the transition function one token; it "
                                            "has str"):
            NetOperations.build([
                Place("In", Annotated[int, "count"], [1]), Place("Out", int),
                Transition("T", function, inputs=[make("x", "In")], outputs=[Arcs.output("out", "Out")]),
            ])


class TestTheEngineReadsWhatAnArcDeclares:

    @pytest.mark.parametrize("read_first", [True, False])
    def test_an_arc_that_leaves_its_token_shares_a_place_with_one_that_takes(self, read_first):
        """Each has a token of its own, chosen in declaration order: the read token
        stays where it was."""
        def function(view: int, x: int) -> int:
            return x * 10 + view

        view, take = Arcs.read("view", "In"), Arcs.take("x", "In")
        built = net(*((view, take) if read_first else (take, view)), function=function, outputs=[Arcs.output("out", "Out")])
        asyncio.run(fire_and_land(built, times=1))
        assert built.place_named("Out").tokens == ([21] if read_first else [12])
        assert built.place_named("In").tokens == ([1] if read_first else [2])

    @pytest.mark.parametrize("arc, needs", [
        (Arcs.take("x", "In"), True), (Arcs.take("x", "In", list_of="all", at_least=1), True),
        (Arcs.take("x", "In", list_of="all"), False), (Arcs.read("x", "In", list_of="all"), False),
        (Arcs.read("x", "In"), True),
        (Arcs.read("x", "In", list_of=2), True), (Arcs.inhibit("x", "In"), False),
    ])
    def test_an_arc_of_all_with_no_least_needs_no_token(self, arc, needs):
        assert NetCheck.requires_presence(arc) is needs

    def test_a_reset_arc_with_no_least_moves_nothing_for_sure(self):
        built = net(Arcs.take("xs", "In", list_of="all"), function=every, outputs=[Arcs.output("in", "In")])
        NetCheck.assert_acyclic(built)
        with pytest.raises(ValueError, match="Source transitions .*: T"):
            NetCheck.assert_no_source_transitions(built)
        looped = net(Arcs.take("xs", "In", list_of="all", at_least=1), function=every, outputs=[Arcs.output("in", "In")])
        with pytest.raises(ValueError, match="cycle"):
            NetCheck.assert_acyclic(looped)


class Box(BaseModel):
    n: int


def a_box(x: Box) -> int:
    return x.n


def boxes(x: list[Box]) -> int:
    return len(x)


def no_box() -> int:
    return 0


def listed(arc: InputArc) -> dict:
    """``arc``, the one input of ``T``, as the topology lists it."""
    function = no_box if arc.does == "inhibit" else boxes if NetCheck.hands_a_list(arc) else a_box
    built = NetOperations.build([
        Place("In", Box, [Box(n=1)], keys=("n",)),
        Place("Out", int),
        Transition("T", function, inputs=[arc], outputs=[Arcs.output("out", "Out")]),
    ], params={"few": 2, "load": 5})
    [entry] = [entry for entry in Topologies.of(built).wire()["arcs"] if entry["direction"] == "in"]
    return entry


ONE = {"function": "equal", "key": "n", "value": 1}


class TestTheWire:
    """PROTOCOL.md §5.1: an input arc is its name, place, transition, direction and
    what it does; one that takes or reads its ``list_of`` where it declares one,
    with ``at_least`` exactly when that is all, and an inhibitor arc its count;
    ``filter`` only when it has one."""

    @pytest.mark.parametrize("arc, declared", [
        (Arcs.take("x", "In"), {"does": "take"}),
        (Arcs.take("x", "In", filter=Filters.equal("n", 1)), {"does": "take", "filter": ONE}),
        (Arcs.take("x", "In", list_of="all", at_least=1), {"does": "take", "list_of": "all", "at_least": 1}),
        (Arcs.take("x", "In", list_of="all"), {"does": "take", "list_of": "all", "at_least": 0}),
        (Arcs.take("x", "In", list_of="all", at_most=5), {"does": "take", "list_of": "all", "at_least": 0, "at_most": 5}),
        (Arcs.take("x", "In", list_of="all", at_least=Parameter("few"), at_most=Parameter("load")),
         {"does": "take", "list_of": "all", "at_least": {"parameter": "few"}, "at_most": {"parameter": "load"}}),
        (Arcs.read("x", "In"), {"does": "read"}),
        (Arcs.read("x", "In", filter=Filters.equal("n", 1)), {"does": "read", "filter": ONE}),
        (Arcs.read("x", "In", list_of="all"), {"does": "read", "list_of": "all", "at_least": 0}),
        (Arcs.take("x", "In", list_of=1), {"does": "take", "list_of": 1}),
        (Arcs.read("x", "In", list_of=1), {"does": "read", "list_of": 1}),
        (Arcs.take("x", "In", list_of=3), {"does": "take", "list_of": 3}),
        (Arcs.read("x", "In", list_of=2), {"does": "read", "list_of": 2}),
        (Arcs.take("x", "In", list_of="all", at_least=2, filter=Filters.equal("n", 1)),
         {"does": "take", "list_of": "all", "at_least": 2, "filter": ONE}),
        (Arcs.read("x", "In", list_of="all", at_least=1), {"does": "read", "list_of": "all", "at_least": 1}),
        (Arcs.inhibit("x", "In"), {"does": "inhibit", "count": 1}),
        (Arcs.inhibit("x", "In", count=2, filter=Filters.equal("n", 1)),
         {"does": "inhibit", "count": 2, "filter": ONE}),
    ], ids=[
        "take", "take with a filter", "take all, at least 1", "take all, at least 0", "take all, at most 5",
        "take all within parameters", "read", "read with a filter",
        "read all", "take a list of 1", "read a list of 1", "take 3", "read 2", "take all with a filter, at least 2",
        "read all, at least 1", "inhibit", "inhibit 2 with a filter",
    ])
    def test_an_input_arc_says_what_it_declares(self, arc, declared):
        entry = listed(arc)
        assert entry == {"name": "x", "place": "In", "transition": "T", "direction": "in", **declared}
        assert list(entry)[:5] == ["name", "place", "transition", "direction", "does"], "as §5.1 writes it"

    @pytest.mark.parametrize("entry, why", [
        ({"does": "take", "count": 1}, "input arc 'x' takes and has count 1; an arc that takes or reads carries "
                                       "list_of where it declares one, and an inhibitor arc alone a count"),
        ({"does": "read", "count": "all", "at_least": 0}, "input arc 'x' reads and has count \"all\""),
        ({"does": "inhibit", "list_of": 1}, "input arc 'x' inhibits and has list_of 1; an inhibitor arc carries a "
                                            "count"),
        ({"does": "inhibit", "count": "all"}, "input arc 'x' inhibits and has count \"all\"; an inhibitor arc's count "
                                              "is a number"),
        ({"direction": "out", "list_of": 1, "count": 1}, "output arc 'x' has list_of 1; an output arc carries a "
                                                         "count or a range"),
        ({"does": "take", "list_of": 0}, "greater than or equal to 1"),
        ({"does": "take", "at_most": 5}, "input arc 'x' has at_most 5; only an arc that takes all carries an at_most, or a "
                                         "limit that is a net parameter"),
        ({"does": "take", "list_of": 3, "at_most": 3}, "has at_most 3; only an arc that takes all"),
        ({"does": "read", "list_of": "all", "at_least": 0, "at_most": 5}, "has at_most 5; only an arc that takes all"),
        ({"does": "read", "list_of": "all", "at_least": {"parameter": "few"}}, "has at_least {\"parameter\": \"few\"}; only "
                                                                              "an arc that takes all"),
        ({"does": "inhibit", "count": 1, "at_most": 5}, "has at_most 5; only an arc that takes all"),
        ({"does": "take", "list_of": "all", "at_least": 0, "at_most": 0}, "has at_most 0; an input arc's most is a number "
                                                                          "of 1 or more, or a net parameter"),
        ({"does": "take", "list_of": "all", "at_least": 0, "at_most": "any"}, "has at_most \"any\"; an input arc's most is"),
        ({"does": "take", "list_of": "all", "at_least": 0, "at_most": {"as_many_as": "y"}}, "an input arc's most is a number"),
        ({"does": "take", "list_of": "all", "at_least": 6, "at_most": 5}, "has at_least 6 above at_most 5"),
    ], ids=["a take's count", "a read's count", "an inhibitor's list", "an inhibitor's count of all", "an output's list",
            "a list of 0", "a most of one token", "a most of a number", "a survey's most", "a survey's parameter",
            "an inhibitor's most", "a most of 0", "a most of any", "a most that follows", "a least above a most"])
    def test_a_reader_refuses_what_an_arc_cannot_carry(self, entry, why):
        with pytest.raises(ValidationError, match=why):
            wire.Arc.model_validate({"name": "x", "place": "In", "transition": "T", "direction": "in", **entry})

    @pytest.mark.parametrize("limits, why", [
        ({"at_least": 0, "at_most": {"parameter": "load"}}, "reads its range from a net parameter; an output arc's is of numbers"),
        ({"at_least": 0, "at_most": 2.5}, "has a limit that is no whole number; tokens are counted"),
    ], ids=["a parameter", "a real number"])
    def test_a_reader_refuses_a_range_of_tokens_that_only_an_amount_has(self, limits, why):
        """An output arc alone does not tell: its place does, which its topology lists."""
        def copy(number: int) -> int:
            return number

        net = NetOperations.build([Place("In", int), Transition("T", copy, outputs=[Arcs.output("x", "In")], inputs=[
            Arcs.take("number", "In"),
        ])])
        told = Topologies.of(net).wire()
        [arc] = [each for each in told["arcs"] if each["name"] == "x"]
        del arc["count"]
        arc.update(limits)
        with pytest.raises(ValidationError, match=f"output arc 'x' {why}"):
            wire.Topology.model_validate(told)

    def test_a_reader_keeps_the_limits_of_an_arc_that_does_what_it_does_not_know(self):
        entry = {"name": "x", "place": "In", "transition": "T", "direction": "in", "does": "sift", "at_most": 3}
        assert wire.Arc.model_validate(entry).wire() == entry

    @pytest.mark.parametrize("does", ["take", "read"])
    def test_a_reader_reads_an_arc_with_neither_as_one_token_and_keeps_a_list_of_one(self, does):
        base = {"name": "x", "place": "In", "transition": "T", "direction": "in", "does": does}
        one = wire.Arc.model_validate(base)
        assert (one.list_of, one.count) == (None, None) and one.wire() == base
        listed = wire.Arc.model_validate({**base, "list_of": 1})
        assert listed.list_of == 1 and listed.wire() == {**base, "list_of": 1}

    def test_an_output_arc_on_the_wire_is_its_name_place_and_transition_and_count(self):
        def split(x: Box) -> Results:
            return Results(number=x.n, note="seen")

        built = NetOperations.build([
            Place("In", Box, [Box(n=1)]),
            Place("Numbers", int),
            Place("Notes", str),
            Place("Again", int),
            Transition("Split", split, inputs=[Arcs.take("x", "In")], outputs=[
                Arcs.output("note", "Notes"), Arcs.output("number", "Numbers"),
            ]),
            Transition("Count", boxes, inputs=[Arcs.take("x", "In", list_of="all", at_least=1)],
                       outputs=[Arcs.output("total", "Again")]),
        ])
        outputs = [entry for entry in Topologies.of(built).wire()["arcs"] if entry["direction"] == "out"]
        assert outputs == [
            {"name": "note", "place": "Notes", "transition": "Split", "direction": "out", "count": 1},
            {"name": "number", "place": "Numbers", "transition": "Split", "direction": "out", "count": 1},
            {"name": "total", "place": "Again", "transition": "Count", "direction": "out", "count": 1},
        ]
