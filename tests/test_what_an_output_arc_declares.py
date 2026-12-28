"""What an output arc declares: how many tokens each firing produces along it, an
exact count or a range, a number that follows what an input arc took, and the input
arc whose tokens it passes on. Refused when the net is built where it cannot hold,
checked as each firing lands, and drawn at the arc's head."""

import asyncio
from collections.abc import Sequence
from typing import Annotated, Any, Optional, TypeAlias

import pytest
from pydantic import BaseModel, ValidationError

import petritype
from petritype import (
    Arcs, AsManyAs, Net, NetOperations, OutputArc, PassOn, Place, Placement, Placements, Results, Transition,
    TransitionFailedError,
)

from firing_helpers import fire_and_land

type Row = list[int]
OldRow: TypeAlias = list[int]


class Parcel(BaseModel):
    id: int


def parcels(*ids: int) -> list[Parcel]:
    return [Parcel(id=n) for n in ids]


def fire(net: Net) -> None:
    asyncio.run(fire_and_land(net))


def fails_as_it_lands(net: Net, *said: str) -> str:
    """Fire ``net``: the firing fails as it lands, of kind ``result``, with every
    place as it was; the message of what it met, which holds each of ``said``."""
    before = {place.name: (list(place.tokens), place.token_ids) for place in net.places if isinstance(place, Place)}
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert firing is not None and firing.outcome is not None
    assert not firing.outcome.landed and firing.outcome.kind == "result"
    error = firing.outcome.error
    assert isinstance(error, TransitionFailedError) and "as it landed" in str(error)
    message = str(error.__cause__)
    for words in said:
        assert words in message
    after = {place.name: (list(place.tokens), place.token_ids) for place in net.places if isinstance(place, Place)}
    assert after == before, "nothing lands and the tokens are back"
    return message


def a_net(
    function, outputs: list[OutputArc], *, taken: Optional[list] = None, count: Any = "all", placement: Any = None,
    **places,
) -> Net:
    """``Dock -Ship-> ...``: ``parcels`` takes from ``Dock`` (every parcel unless
    ``count`` says, 1 for one token, handed as itself), ``parcel`` from ``Spare``, and the outputs go to places of
    parcels, ``Out``, ``Rest`` and ``Back``, unless ``places`` types them otherwise."""
    kinds = {"Out": Parcel, "Rest": Parcel, "Back": Parcel, **places}
    return NetOperations.build([
        Place("Dock", Parcel, taken if taken is not None else parcels(1, 2, 3)),
        Place("Spare", Parcel, parcels(9)),
        *(Place(name, kind) for name, kind in kinds.items()),
        Transition("Ship", function, outputs=outputs, placement_function=placement, inputs=[
            Arcs.take("parcels", "Dock", list_of=count, at_least=1) if count == "all" else
            Arcs.take("parcels", "Dock", list_of=None if count == 1 else count),
            Arcs.take("parcel", "Spare"),
        ]),
    ])


# --- A: the declarations ------------------------------------------------------------------------


class TestTheDeclarations:

    def test_an_arc_that_declares_nothing_carries_one_token(self):
        arc = Arcs.output("out", "Out")
        assert (arc.count, arc.at_least, arc.at_most, arc.passes_on) == (None, None, None, None)
        assert Arcs.allows(arc) == (1, 1) and Arcs.counted_by(arc) is None and Arcs.count_words(arc) == "1"

    @pytest.mark.parametrize("declared, took, allows, words", [
        ({"count": 3}, None, (3, 3), "3"),
        ({"count": 1}, None, (1, 1), "1"),
        ({"count": Arcs.as_many_as("parcels")}, 4, (4, 4), "as many as parcels"),
        ({"at_least": 0, "at_most": 1}, None, (0, 1), "0..1"),
        ({"at_most": 12}, None, (0, 12), "0..12"),
        ({"at_least": 2, "at_most": 12}, None, (2, 12), "2..12"),
        ({"at_least": 1, "at_most": "any"}, None, (1, None), "1..any"),
        ({"at_most": Arcs.as_many_as("parcels")}, 4, (0, 4), "0..as many as parcels"),
        ({"at_least": 2, "at_most": Arcs.as_many_as("parcels")}, 4, (2, 4), "2..as many as parcels"),
        ({"passes_on": "parcels"}, 4, (4, 4), "as many as parcels"),
        ({"passes_on": "parcels", "at_least": 0}, 4, (0, 4), "0..as many as parcels"),
        ({"passes_on": "parcels", "count": 1}, None, (1, 1), "1"),
        ({"passes_on": "parcels", "at_least": 0, "at_most": 1}, None, (0, 1), "0..1"),
        ({"passes_on": "parcels", "at_most": "any"}, None, (0, None), "0..any"),
    ])
    def test_what_each_form_allows_and_how_it_is_written(self, declared, took, allows, words):
        arc = Arcs.output("out", "Out", **declared)
        assert Arcs.allows(arc, took) == allows
        assert Arcs.count_words(arc) == words

    @pytest.mark.parametrize("declared, counted_by", [
        ({}, None),
        ({"count": 2}, None),
        ({"count": Arcs.as_many_as("parcels")}, "parcels"),
        ({"at_most": Arcs.as_many_as("parcels")}, "parcels"),
        ({"at_most": "any"}, None),
        ({"passes_on": "parcels"}, "parcels"),
        ({"passes_on": "parcels", "at_least": 1}, "parcels"),
        ({"passes_on": "parcels", "count": 1}, None),
        ({"passes_on": "parcels", "at_most": Arcs.as_many_as("parcel")}, "parcel"),
    ])
    def test_the_input_arc_an_arc_is_counted_by(self, declared, counted_by):
        assert Arcs.counted_by(Arcs.output("out", "Out", **declared)) == counted_by

    def test_what_an_arc_counted_by_an_input_arc_allows_needs_what_that_arc_took(self):
        with pytest.raises(ValueError, match="as many tokens as input arc 'parcels' took.*give took"):
            Arcs.allows(Arcs.output("out", "Out", passes_on="parcels"))

    def test_as_many_as_names_an_input_arc_and_cannot_be_changed(self):
        many = Arcs.as_many_as("parcels")
        assert many == AsManyAs(arc="parcels") and petritype.AsManyAs is AsManyAs
        with pytest.raises(ValidationError):
            many.arc = "other"  # type: ignore[misc]
        with pytest.raises(ValidationError, match="empty string"):
            Arcs.as_many_as("")

    def test_the_constructor_and_the_model_declare_alike(self):
        made = Arcs.output("out", "Out", passes_on="parcels", at_least=0)
        assert made == OutputArc(name="out", place="Out", passes_on="parcels", at_least=0)


# --- B: refused when the net is built -----------------------------------------------------------


class TestRefusedWhenBuilt:

    @pytest.mark.parametrize("declared, said", [
        ({"count": 0}, "has count 0; an exact count is 1 or more"),
        ({"count": -2}, "has count -2; an exact count is 1 or more"),
        ({"at_most": 0}, "has at_most=0; a most is 1 or more"),
        ({"at_least": -1, "at_most": 2}, "has at_least=-1; a least is a number of tokens, 0 or more"),
        ({"at_least": 3, "at_most": 2}, "has at_least=3 above at_most=2"),
        ({"count": 2, "at_least": 0}, "declares both a count and a range"),
        ({"count": 2, "at_most": 3}, "declares both a count and a range"),
        ({"count": Arcs.as_many_as("parcels"), "at_most": "any"}, "declares both a count and a range"),
    ])
    def test_a_number_an_arc_cannot_carry(self, declared, said):
        with pytest.raises(ValidationError) as refused:
            NetOperations.build([Place("Out", int), Transition("Make", list, outputs=[Arcs.output("out", "Out", **declared)])])
        assert f"output arc 'out' to 'Out' {said}" in str(refused.value)

    @pytest.mark.parametrize("declared", [{"count": True}, {"count": 1.0}, {"at_most": "many"}, {"at_least": "0"}])
    def test_a_number_is_a_whole_number(self, declared):
        with pytest.raises(ValidationError):
            Arcs.output("out", "Out", **declared)

    @pytest.mark.parametrize("least", [0, 1, 3])
    def test_a_least_with_no_most_is_refused_unless_the_arc_passes_on(self, least):
        with pytest.raises(ValidationError) as refused:
            NetOperations.build([Place("Out", int), Transition("Make", list, outputs=[Arcs.output("out", "Out", at_least=least)])])
        message = str(refused.value)
        assert f"has at_least={least} and no most; declare a most" in message
        assert 'at_most=12' in message and 'at_most="any"' in message and 'Arcs.as_many_as("arc")' in message
        assert Arcs.allows(Arcs.output("out", "Out", at_least=least, passes_on="parcels"), 5) == (least, 5)

    @pytest.mark.parametrize("declared, how", [
        ({"count": Arcs.as_many_as("crates")}, "carries as many as input arc 'crates' took"),
        ({"at_most": Arcs.as_many_as("crates")}, "carries as many as input arc 'crates' took"),
        ({"passes_on": "crates"}, "passes on the tokens of input arc 'crates'"),
        ({"passes_on": "crates", "at_least": 0}, "passes on the tokens of input arc 'crates'"),
    ])
    def test_an_arc_named_that_is_no_input_arc_of_the_transition(self, declared, how):
        with pytest.raises(ValidationError) as refused:
            Transition("Ship", lambda parcels, label: None, inputs=[
                Arcs.take("parcels", "Dock", list_of="all"), Arcs.read("label", "Labels"),
            ], outputs=[Arcs.output("out", "Out", **declared)])
        assert (
            f"output arc 'out' of transition 'Ship' {how}, which is not an input arc of the transition; name one of "
            f"its input arcs that take: 'parcels'"
        ) in str(refused.value)

    @pytest.mark.parametrize("declared, kind", [
        ({"passes_on": "label"}, "read arc 'label'"),
        ({"count": Arcs.as_many_as("labels")}, "survey arc 'labels'"),
        ({"at_most": Arcs.as_many_as("hold")}, "inhibitor arc 'hold'"),
    ])
    def test_an_arc_named_that_does_not_take(self, declared, kind):
        with pytest.raises(ValidationError) as refused:
            Transition("Ship", lambda parcel, label, labels: None, inputs=[
                Arcs.take("parcel", "Dock"), Arcs.read("label", "Labels"),
                Arcs.read("labels", "Labels", list_of="all"), Arcs.inhibit("hold", "Holds"),
            ], outputs=[Arcs.output("out", "Out", **declared)])
        assert f"but {kind} does not take: an output arc names only an input arc that takes" in str(refused.value)

    @pytest.mark.parametrize("declared, said", [
        ({"count": 3}, "declares count=3"),
        ({"at_least": 0, "at_most": 3}, "declares at_most=3"),
        ({"at_least": 3}, "declares at_least=3"),
        ({"at_least": 3, "at_most": "any"}, "declares at_least=3"),
        ({"at_least": 3, "at_most": Arcs.as_many_as("parcels")}, "declares at_least=3"),
    ])
    def test_an_arc_that_passes_on_more_than_its_input_arc_takes(self, declared, said):
        with pytest.raises(ValidationError) as refused:
            Transition("Ship", lambda parcels: None, inputs=[Arcs.take("parcels", "Dock", list_of=2)],
                       outputs=[Arcs.output("out", "Out", passes_on="parcels", **declared)])
        assert (
            f"output arc 'out' of transition 'Ship' passes on the tokens of input arc 'parcels', which takes 2, but "
            f"{said}: it cannot pass on more than that arc took. Declare 2 or fewer, or leave the number out to pass on "
            f"all it took"
        ) in str(refused.value)

    @pytest.mark.parametrize("list_of", [None, 1], ids=["one token", "a list of one"])
    def test_an_arc_that_passes_on_more_than_one_token_taken_is_refused(self, list_of):
        """A list of one is one token taken, as the arc that declares none is."""
        with pytest.raises(ValidationError) as refused:
            Transition("Ship", lambda parcel: None, inputs=[Arcs.take("parcel", "Dock", list_of=list_of)],
                       outputs=[Arcs.output("out", "Out", passes_on="parcel", count=2)])
        assert "input arc 'parcel', which takes 1, but declares count=2" in str(refused.value)
        Transition("Ship", lambda parcel: None, inputs=[Arcs.take("parcel", "Dock", list_of=list_of)],
                   outputs=[Arcs.output("out", "Out", passes_on="parcel", count=1)])

    @pytest.mark.parametrize("declared", [
        {"count": 2}, {"count": 1}, {"at_least": 0, "at_most": 2}, {"at_least": 2}, {"at_most": "any"},
        {"at_most": Arcs.as_many_as("parcels")},
    ])
    def test_an_arc_that_passes_on_no_more_than_its_input_arc_takes(self, declared):
        Transition("Ship", lambda parcels: None, inputs=[Arcs.take("parcels", "Dock", list_of=2)],
                   outputs=[Arcs.output("out", "Out", passes_on="parcels", **declared)])

    def test_an_arc_that_passes_on_the_tokens_of_an_arc_that_takes_all_declares_any_number(self):
        Transition("Ship", lambda parcels: None, inputs=[Arcs.take("parcels", "Dock", list_of="all")],
                   outputs=[Arcs.output("out", "Out", passes_on="parcels", count=5)])

    @staticmethod
    def a_transition_passing_on_parcels(**declared) -> Transition:
        return Transition("Ship", lambda parcels, parcel: None, inputs=[
            Arcs.take("parcels", "Dock", list_of="all"), Arcs.take("parcel", "Spare"),
        ], outputs=[Arcs.output("out", "Out", passes_on="parcels", **declared)])

    @pytest.mark.parametrize("declared, said", [
        ({"count": Arcs.as_many_as("parcel")}, "count=Arcs.as_many_as('parcel')"),
        ({"at_most": Arcs.as_many_as("parcel")}, "at_most=Arcs.as_many_as('parcel')"),
        ({"at_least": 0, "at_most": Arcs.as_many_as("parcel")}, "at_most=Arcs.as_many_as('parcel')"),
    ])
    def test_an_arc_that_passes_on_follows_the_number_of_no_other_arc(self, declared, said):
        with pytest.raises(ValidationError) as refused:
            self.a_transition_passing_on_parcels(**declared)
        assert (
            f"output arc 'out' of transition 'Ship' passes on the tokens of input arc 'parcels', but declares {said}: "
            f"a passed-on arc's number can follow only the arc it passes on. Declare Arcs.as_many_as('parcels') or "
            f"a fixed number"
        ) in str(refused.value)

    @pytest.mark.parametrize("declared", [
        {"count": Arcs.as_many_as("parcels")}, {"at_most": Arcs.as_many_as("parcels")},
        {"at_least": 1, "at_most": Arcs.as_many_as("parcels")},
    ])
    def test_an_arc_that_passes_on_follows_the_number_of_the_arc_it_passes_on(self, declared):
        assert self.a_transition_passing_on_parcels(**declared).outputs[0].passes_on == "parcels"

    def test_an_arc_that_passes_nothing_on_follows_the_number_of_any_arc_that_takes(self):
        Transition("Ship", lambda parcels, parcel: None, inputs=[
            Arcs.take("parcels", "Dock", list_of="all"), Arcs.take("parcel", "Spare"),
        ], outputs=[Arcs.output("out", "Out", count=Arcs.as_many_as("parcel")),
                    Arcs.output("rest", "Rest", at_most=Arcs.as_many_as("parcels"))])

    @pytest.mark.parametrize("list_of, took", [(None, 1), (1, 1), (3, 3)], ids=["one token", "a list of one", "three"])
    def test_a_least_above_what_the_arc_its_most_follows_takes_is_refused(self, list_of, took):
        """No firing could keep to it (``rules/arcs.md`` 22)."""
        def ship(least: int) -> Transition:
            return Transition("Ship", lambda parcels: None, inputs=[Arcs.take("parcels", "Dock", list_of=list_of)],
                              outputs=[Arcs.output("out", "Out", at_least=least, at_most=Arcs.as_many_as("parcels"))])

        with pytest.raises(ValidationError) as refused:
            ship(took + 1)
        assert (
            f"output arc 'out' of transition 'Ship' declares {took + 1}..as many as parcels, a least above its most: "
            f"no firing can keep to it"
        ) in str(refused.value)
        assert ship(took).outputs[0].at_least == took

    def test_a_least_whose_most_follows_an_arc_that_takes_all_may_be_any_number(self):
        Transition("Ship", lambda parcels: None, inputs=[Arcs.take("parcels", "Dock", list_of="all")],
                   outputs=[Arcs.output("out", "Out", at_least=5, at_most=Arcs.as_many_as("parcels"))])


def a_function(annotation: Any, count: Any = "all"):
    """A transition function whose return annotation is ``annotation``, taking
    ``parcels`` (as ``count`` hands them) and ``parcel``, that returns nothing a
    test reads: only its annotation is."""
    def function(parcels, parcel):
        return None

    function.__annotations__ = {"parcels": Parcel if count == 1 else list[Parcel], "parcel": Parcel}
    if annotation is not None:
        function.__annotations__["return"] = annotation
    return function


def refused(annotation: Any, outputs: list[OutputArc], **places) -> str:
    with pytest.raises(TypeError) as refusal:
        a_net(a_function(annotation), outputs, **places)
    return str(refusal.value)


class TestATransitionFunctionTypeThatDoesNotFitItsArc:

    @pytest.mark.parametrize("annotation, declared", [
        (Parcel, {"count": 2}),
        (Parcel, {"at_least": 0, "at_most": 1}),
        (Parcel, {"at_most": "any"}),
        (Parcel, {"count": Arcs.as_many_as("parcels")}),
        (PassOn[Parcel], {"passes_on": "parcels"}),
        (PassOn[Parcel], {"passes_on": "parcel", "at_least": 0}),
    ])
    def test_one_token_along_an_arc_that_is_not_exactly_one_by_a_fixed_number(self, annotation, declared):
        message = refused(annotation, [Arcs.output("out", "Out", **declared)])
        assert "transition 'Ship' returns" in message and "along output arc 'out' to 'Out': one token" in message
        assert f"which declares {Arcs.count_words(Arcs.output('out', 'Out', **declared))}" in message

    @pytest.mark.parametrize("annotation, declared", [
        (Parcel, {}),
        (Parcel, {"count": 1}),
        (Parcel, {"at_least": 1, "at_most": 1}),
        (PassOn[Parcel], {"passes_on": "parcel"}),
        (PassOn[Parcel], {"passes_on": "parcels", "count": 1}),
    ])
    def test_one_token_along_an_arc_of_exactly_one_builds(self, annotation, declared):
        a_net(a_function(annotation), [Arcs.output("out", "Out", **declared)])

    def test_exactly_one_follows_an_input_arc_that_takes_one(self):
        net = a_net(a_function(PassOn[Parcel], count=1), [Arcs.output("out", "Out", passes_on="parcels")], count=1)
        assert net.transitions[0].outputs[0].passes_on == "parcels"

    @pytest.mark.parametrize("declared", [{}, {"count": 1}, {"at_most": "any"}, {"at_least": 1, "at_most": 1}])
    def test_none_or_one_along_an_arc_that_is_not_a_range_of_none_to_one(self, declared):
        message = refused(Optional[Parcel], [Arcs.output("out", "Out", **declared)])
        assert "along output arc 'out' to 'Out': none or one token" in message
        assert "Declare at_least=0, at_most=1 on the arc" in message

    @pytest.mark.parametrize("annotation, declared", [
        (Optional[Parcel], {"at_least": 0, "at_most": 1}),
        (Parcel | None, {"at_most": 1}),
        (Optional[PassOn[Parcel]], {"passes_on": "parcel", "at_least": 0}),
    ])
    def test_none_or_one_along_a_range_of_none_to_one_builds(self, annotation, declared):
        a_net(a_function(annotation), [Arcs.output("out", "Out", **declared)])

    @pytest.mark.parametrize("place_type", [Optional[Parcel], Parcel | None, Any], ids=["Optional", "a union", "Any"])
    @pytest.mark.parametrize("declared", [{}, {"count": 1}, {"at_least": 1, "at_most": 1}],
                             ids=["nothing", "a count of 1", "a range of 1 to 1"])
    def test_none_or_one_at_a_place_that_admits_none_fits_an_arc_of_exactly_one(self, place_type, declared):
        """``None`` along an arc of exactly 1 into a place that admits ``None`` is
        one token, so ``Optional[T]`` says one token there and builds; a range of 0
        to 1 builds too, ``None`` landing nothing along it; any other number is
        refused as at any place."""
        a_net(a_function(Optional[Parcel]), [Arcs.output("out", "Out", **declared)], Out=place_type)
        a_net(a_function(Optional[Parcel]), [Arcs.output("out", "Out", at_least=0, at_most=1)], Out=place_type)
        message = refused(Optional[Parcel], [Arcs.output("out", "Out", at_least=0, at_most="any")], Out=place_type)
        assert message.endswith("none or one token, which declares 0..any. Declare at_least=0, at_most=1 on the arc")

    def test_none_or_one_at_a_place_that_does_not_admit_none_needs_a_range_of_none_to_one(self):
        """At a place that does not admit ``None``, a ``None`` along an arc of
        exactly 1 is no token it takes, so ``Optional[T]`` is refused there, saying
        why."""
        message = refused(Optional[Parcel], [Arcs.output("out", "Out")])
        assert message.endswith(
            "along output arc 'out' to 'Out': none or one token, which declares 1. None along an arc of exactly 1 "
            "is a token only where its place admits None, and Parcel does not. Declare at_least=0, at_most=1 on "
            "the arc"
        )
        a_net(a_function(Optional[Parcel]), [Arcs.output("out", "Out", at_least=0, at_most=1)])

    @pytest.mark.parametrize("place_type", [int | str, Optional[int]], ids=["a union", "Optional"])
    def test_a_result_fits_a_place_whose_type_admits_it(self, place_type):
        def number(parcel: Parcel) -> int:
            return parcel.id

        net = NetOperations.build([
            Place("Dock", Parcel, parcels(4)), Place("Out", place_type),
            Transition("Ship", number, inputs=[Arcs.take("parcel", "Dock")], outputs=[Arcs.output("out", "Out")]),
        ])
        asyncio.run(fire_and_land(net))
        assert net.place("Out").tokens == [4]

    @pytest.mark.parametrize("place_type, returns", [
        (Optional[Row], list[int]),
        (Optional[Annotated[Row, "rows"]], list[int]),
        (Annotated[Optional[int], "id"], int),
        (Optional[Annotated[int, "id"]], int),
        (Annotated[int, "id"], int),
        (Annotated[int, "id"], Annotated[int, "id"]),
    ], ids=["an alias of a list in an Optional", "an annotated alias in an Optional", "an annotated Optional",
            "an annotated type in an Optional", "an annotated type", "an annotated type, annotated alike"])
    def test_a_result_fits_a_place_whose_type_admits_it_through_an_alias_and_annotated(self, place_type, returns):
        def number(parcel: Parcel):
            return [parcel.id] if returns == list[int] else parcel.id

        number.__annotations__["return"] = returns
        net = NetOperations.build([
            Place("Dock", Parcel, parcels(4)), Place("Out", place_type),
            Transition("Ship", number, inputs=[Arcs.take("parcel", "Dock")], outputs=[Arcs.output("out", "Out")]),
        ])
        asyncio.run(fire_and_land(net))
        assert net.place("Out").tokens == [[4] if returns == list[int] else 4]

    @pytest.mark.parametrize("place_type", [
        list[int], Row, OldRow, Optional[list[int]], Annotated[list[int], "rows"], Optional[Annotated[Row, "rows"]],
    ], ids=["a list", "a type alias", "an old-style alias", "optional", "annotated", "an optional annotated alias"])
    def test_one_value_lands_nowhere_at_a_place_of_lists_of_its_type(self, place_type):
        """A place of lists takes a list as one token, so a result of ``int`` lands
        nowhere at a place of ``list[int]``, however its type is wrapped: refused
        when the net is built, whether the place is the only one, or beside one
        the result lands at, along arcs that must carry a token or may carry none."""
        def number(parcel: Parcel) -> int:
            return parcel.id

        out = Arcs.output("out", "Out")
        out_or_none = Arcs.output("out", "Out", at_least=0, at_most=1)
        lists, lists_or_none = Arcs.output("lists", "Lists"), Arcs.output("lists", "Lists", at_most=1)
        for outputs in ([lists], [out, lists], [out, lists_or_none], [out_or_none, lists_or_none]):
            with pytest.raises(TypeError) as refusal:
                NetOperations.build([
                    Place("Dock", Parcel, parcels(4)), Place("Lists", place_type), Place("Out", int),
                    Transition("Ship", number, inputs=[Arcs.take("parcel", "Dock")], outputs=outputs),
                ])
            assert str(refusal.value).startswith(
                "Type mismatch for return arc from transition 'Ship' to place 'Lists': place type"
            )

    def test_a_bare_list_names_no_element_type_so_lands_only_at_a_place_of_lists(self):
        """The fit is judged as written (``NetCheck.lands_by_annotation``): a bare
        ``list`` shows no element type, so it fits no place of ``Any`` as its
        elements, where ``list[Any]`` does."""
        def build(returns: Any, place_type: Any, **declared) -> Net:
            def numbers(parcel: Parcel):
                return [parcel.id]

            numbers.__annotations__["return"] = returns
            return NetOperations.build([
                Place("Dock", Parcel, parcels(4)), Place("Out", place_type),
                Transition("Ship", numbers, inputs=[Arcs.take("parcel", "Dock")],
                           outputs=[Arcs.output("out", "Out", **declared)]),
            ])

        with pytest.raises(TypeError, match="Type mismatch for return arc from transition 'Ship' to place 'Out'"):
            build(list, Any, at_most="any")
        for returns, place_type, declared, lands in (
            (list[Any], Any, {"at_most": "any"}, [4]), (list, list, {}, [[4]]),
        ):
            net = build(returns, place_type, **declared)
            asyncio.run(fire_and_land(net))
            assert net.place("Out").tokens == lands

    def test_a_list_lands_at_a_place_of_its_element_type_as_its_elements(self):
        """The other way round a result fits: a ``list[int]`` lands at a place of
        ``int``, a token for each element, along an arc that declares how many."""
        def numbers(parcel: Parcel) -> list[int]:
            return [parcel.id, parcel.id + 1]

        net = NetOperations.build([
            Place("Dock", Parcel, parcels(4)), Place("Out", int),
            Transition("Ship", numbers, inputs=[Arcs.take("parcel", "Dock")],
                       outputs=[Arcs.output("out", "Out", at_most="any")]),
        ])
        asyncio.run(fire_and_land(net))
        assert net.place("Out").tokens == [4, 5]

    def test_a_result_that_two_places_admit_is_refused_when_built(self):
        """A result given by type lands at the one place that admits it, as it does
        when the firing lands, so a value two places admit is refused."""
        def number(parcel: Parcel) -> int:
            return parcel.id

        with pytest.raises(TypeError, match="transition 'Ship' returns int by type, which fits more than one of its "
                                            "output arcs, output arc 'a' to place 'A', output arc 'b' to place 'B'"):
            NetOperations.build([
                Place("Dock", Parcel, parcels(4)), Place("A", int), Place("B", Optional[int]),
                Transition("Ship", number, inputs=[Arcs.take("parcel", "Dock")], outputs=[
                    Arcs.output("a", "A", at_least=0, at_most=1), Arcs.output("b", "B", at_least=0, at_most=1),
                ]),
            ])

    def test_an_optional_result_at_an_optional_place_builds_and_none_lands_nothing(self):
        """The return annotation ``Optional[T]`` fits a place of ``Optional[T]``: the
        place's type admits ``T``."""
        def ship(parcel: Parcel) -> Optional[Parcel]:
            return None if parcel.id == 1 else parcel

        net = NetOperations.build([
            Place("Dock", Parcel, parcels(1, 2)),
            Place("Out", Optional[Parcel]),
            Transition("Ship", ship, inputs=[Arcs.take("parcel", "Dock")],
                       outputs=[Arcs.output("out", "Out", at_least=0, at_most=1)]),
        ])
        asyncio.run(fire_and_land(net, times=2))
        assert net.place("Out").tokens == parcels(2)

    @pytest.mark.parametrize("annotation", [list[Parcel], list[PassOn[Parcel]], Optional[list[Parcel]]])
    def test_several_along_an_arc_that_declares_nothing(self, annotation):
        message = refused(annotation, [Arcs.output("out", "Out")])
        assert "along output arc 'out' to 'Out': a list of tokens, but the arc declares nothing" in message

    @pytest.mark.parametrize("annotation, declared", [
        (list[Parcel], {"at_most": "any"}),
        (list[Parcel], {"count": 2}),
        (list[Parcel], {"count": 1}),
        (list[PassOn[Parcel]], {"passes_on": "parcels"}),
        (list[PassOn[Parcel]], {"passes_on": "parcel"}),
    ])
    def test_several_along_an_arc_that_declares_how_many_builds(self, annotation, declared):
        a_net(a_function(annotation), [Arcs.output("out", "Out", **declared)])

    @pytest.mark.parametrize("place_type", [list[int], Row, Optional[list[int]], list[int] | None],
                             ids=["list", "a type alias", "optional", "a union with none"])
    def test_a_list_at_a_place_of_lists_is_one_token(self, place_type):
        """One list is one token along an arc of exactly 1, so not along one of 0 to
        1; along any other number the value is a list of lists, so one list there is
        refused as one token, not a list of them."""
        a_net(a_function(list[int]), [Arcs.output("out", "Out")], Out=place_type)
        message = refused(list[int], [Arcs.output("out", "Out", at_least=0, at_most=1)], Out=place_type)
        assert "along output arc 'out' to 'Out': one token, which declares 0..1" in message
        message = refused(list[int], [Arcs.output("out", "Out", at_least=0, at_most=2)], Out=place_type)
        assert "along output arc 'out' to 'Out', which declares 0..2 into a place of lists" in message
        assert "and list[int] is one token, not a list of them" in message
        a_net(a_function(list[list[int]]), [Arcs.output("out", "Out", at_least=0, at_most=2)], Out=place_type)

    def test_a_list_at_a_place_of_any_is_several_tokens(self):
        message = refused(list[int], [Arcs.output("out", "Out")], Out=Any)
        assert "along output arc 'out' to 'Out': a list of tokens, but the arc declares nothing" in message

    @pytest.mark.parametrize("annotation, declared", [
        (PassOn[Parcel], {}),
        (PassOn[Parcel], {"count": 1}),
        (list[PassOn[Parcel]], {"at_most": "any"}),
        (Optional[PassOn[Parcel]], {"at_least": 0, "at_most": 1}),
    ])
    def test_passed_on_along_an_arc_that_does_not_pass_on(self, annotation, declared):
        message = refused(annotation, [Arcs.output("out", "Out", **declared)])
        assert "along output arc 'out' to 'Out': tokens passed on, but the arc does not declare passing on" in message
        assert "Declare passes_on with the input arc that took them, one of 'parcels', 'parcel'" in message

    def test_passed_on_names_the_one_input_arc_that_takes(self):
        def function(parcel):
            return PassOn(parcel)

        function.__annotations__ = {"parcel": Parcel, "return": PassOn[Parcel]}
        with pytest.raises(TypeError, match="Declare passes_on='parcel'"):
            NetOperations.build([
                Place("In", Parcel), Place("Out", Parcel),
                Transition("Move", function, inputs=[Arcs.take("parcel", "In")], outputs=[Arcs.output("out", "Out")]),
            ])

    @pytest.mark.parametrize("annotation, declared", [
        (Parcel, {"passes_on": "parcel"}),
        (list[Parcel], {"passes_on": "parcels"}),
        (Optional[Parcel], {"passes_on": "parcel", "at_least": 0}),
    ])
    def test_new_tokens_along_an_arc_that_passes_on(self, annotation, declared):
        message = refused(annotation, [Arcs.output("out", "Out", **declared)])
        assert "along output arc 'out' to 'Out': new tokens, but the arc passes on the tokens of input arc" in message

    @pytest.mark.parametrize("annotation, outputs", [
        (Any, [Arcs.output("out", "Out")]),
        (Results, [Arcs.output("out", "Out", passes_on="parcels", count=5)]),
        (Results | Parcel, [Arcs.output("out", "Out", count=3)]),
        (list[PassOn[Parcel] | Parcel], [Arcs.output("out", "Out", at_most="any")]),
        (list[PassOn[Parcel] | Parcel], [Arcs.output("out", "Out", passes_on="parcels")]),
        (PassOn[Parcel] | Parcel, [Arcs.output("out", "Out", passes_on="parcel")]),
        (PassOn[Parcel] | Parcel, [Arcs.output("out", "Out")]),
        (Parcel | list[Parcel], [Arcs.output("out", "Out")]),
        (Parcel | list[Parcel], [Arcs.output("out", "Out", count=2)]),
        (Parcel | int, [Arcs.output("out", "Out", count=2), Arcs.output("ids", "Ids", count=3)]),
        (PassOn[Parcel] | int, [Arcs.output("out", "Out"), Arcs.output("ids", "Ids", passes_on="parcel")]),
    ], ids=[
        "any", "by name", "by name or by type", "either in a list, as a range", "either in a list, passed on",
        "either alone, passed on", "either alone, new", "one or several, as one", "one or several, as two",
        "routed between two arcs", "routed between two arcs, passed on",
    ])
    def test_where_the_type_does_not_tell_nothing_is_refused(self, annotation, outputs):
        a_net(a_function(annotation), outputs, Ids=int)

    def test_an_unannotated_transition_function_and_a_placement_function_are_left_to_the_landing(self):
        a_net(a_function(None), [Arcs.output("out", "Out", count=2)])
        a_net(a_function(Parcel), [Arcs.output("out", "Out", count=2)],
              placement=Placements.function(lambda value: Placement([("out", value)]), name="to_out"))

    def test_a_result_routed_by_type_tells_the_one_arc_it_always_goes_along(self):
        """``PassOn[Any | Parcel]`` lands whole only at ``Out``, a place of ``Any |
        Parcel``: at ``Names``, a place of ``str``, only a value its ``Any`` stands
        for could land, and such a value fits ``Out`` too and fails the firing. So
        it always goes along ``out``: one token passed on, which the arc must say."""
        def outputs(**declared) -> list[OutputArc]:
            return [Arcs.output("out", "Out", **declared), Arcs.output("names", "Names", at_most=1)]

        message = refused(PassOn[Any | Parcel], outputs(), Out=Any | Parcel, Names=str)
        assert "along output arc 'out' to 'Out': tokens passed on, but the arc does not declare passing on" in message
        message = refused(PassOn[Any | Parcel], outputs(passes_on="parcel", at_least=0), Out=Any | Parcel, Names=str)
        assert "along output arc 'out' to 'Out': one token, which declares 0..as many as parcel" in message
        a_net(a_function(PassOn[Any | Parcel]), outputs(passes_on="parcel"), Out=Any | Parcel, Names=str)


class TestAnArcToAPlaceOfLists:
    """The number an output arc declares says how a list along it is read at a
    place of lists: along an arc of exactly 1 or 0 to 1 it is one token, and along
    any other a list of tokens, each of them a list. So an arc to a place of lists
    may declare any number, and where the transition function's annotation tells,
    it agrees: one list, ``list[int]``, along an arc that carries several is
    refused when the net is built (``tests/test_several_lists_along_one_arc.py``
    has the landing)."""

    MORE_THAN_ONE = [
        ({"count": 2}, "all", "2"),
        ({"at_least": 2, "at_most": 5}, "all", "2..5"),
        ({"at_least": 3, "at_most": "any"}, "all", "3..any"),
        ({"at_least": 2, "at_most": Arcs.as_many_as("parcels")}, "all", "2..as many as parcels"),
        ({"count": Arcs.as_many_as("parcels")}, 3, "as many as parcels"),
        ({"passes_on": "parcels"}, 2, "as many as parcels"),
        ({"passes_on": "parcels", "at_least": 2}, "all", "2..as many as parcels"),
    ]

    @pytest.mark.parametrize("annotation", [None, Any, Results], ids=["none", "any", "results"])
    @pytest.mark.parametrize("declared, count, said", MORE_THAN_ONE)
    def test_more_than_one_token_builds(self, annotation, declared, count, said):
        a_net(a_function(annotation, count), [Arcs.output("out", "Out", **declared)], count=count, Out=list[int])

    @pytest.mark.parametrize("declared, count, said", MORE_THAN_ONE)
    def test_one_list_along_more_than_one_token_is_refused(self, declared, count, said):
        with pytest.raises(TypeError) as refusal:
            a_net(a_function(list[int], count), [Arcs.output("out", "Out", **declared)], count=count, Out=list[int])
        remedy = (
            "Annotate the return list[PassOn[list[int]]] to pass on several lists" if "passes_on" in declared
            else "Annotate the return list[list[int]] for several lists, or declare no number on the arc for one "
            "list as its token"
        )
        assert str(refusal.value) == (
            f"transition 'Ship' returns list[int] along output arc 'out' to 'Out', which declares {said} into a "
            f"place of lists, list[int]: along an arc that declares how many the value is a list of tokens, each of "
            f"them a list[int], and list[int] is one token, not a list of them. {remedy}"
        )

    def test_a_place_of_any_list_holds_lists_too(self):
        """At a place of bare ``list`` too, a list of lists along an arc of 2 is two
        tokens, and a bare ``list`` names no element type, so it is one token."""
        a_net(a_function(list[list]), [Arcs.output("out", "Out", count=2)], Out=list)
        message = refused(list, [Arcs.output("out", "Out", count=2)], Out=list)
        assert "into a place of lists, list: along an arc that declares how many" in message
        assert "and list is one token, not a list of them. Annotate the return list[list]" in message

    @pytest.mark.parametrize("place_type, spelt", [
        (Row, "Row"),
        (OldRow, "list[int]"),
        (Annotated[list[int], "rows"], "typing.Annotated[list[int], 'rows']"),
        (list[int] | None, "list[int] | None"),
        # As written, which Python spells `X | None` from 3.14 on and `typing.Optional[X]` before.
        (Optional[list[int]], str(Optional[list[int]])),
        (Optional[Annotated[Row, "rows"]], str(Optional[Annotated[Row, "rows"]])),
    ], ids=["a type alias", "an old-style alias", "annotated", "a union with none", "optional",
            "an optional annotated alias"])
    @pytest.mark.parametrize("declared, said", [
        ({"count": 2}, "declares 2 for each firing"),
        ({"at_least": 2, "at_most": "any"}, "declares 2..any for each firing"),
    ])
    def test_a_list_type_however_wrapped_holds_lists_too(self, place_type, spelt, declared, said):
        """Two lists land as two tokens; one list, its elements no list, fails as it
        lands, in words that spell the place's type as written."""
        def net(given: Any) -> Net:
            def function(parcels: list[Parcel], parcel: Parcel) -> Results:
                return Results(out=given)

            return a_net(function, [Arcs.output("out", "Out", **declared)], Out=place_type)

        two = net([[1], [2, 3]])
        fire(two)
        assert two.place("Out").tokens == [[1], [2, 3]]
        fails_as_it_lands(net([1, 2]), (
            f"transition 'Ship': output arc 'out' to 'Out' {said} into a place of lists, {spelt}, and along an arc that "
            f"declares how many the value is a list of tokens, each of them a {spelt}, [] for none; the transition "
            f"function gave a list whose element at 0, of type int, is no {spelt}"
        ))

    @pytest.mark.parametrize("declared, count", [
        ({}, "all"),
        ({"count": 1}, "all"),
        ({"at_least": 0, "at_most": 1}, "all"),
        ({"at_most": 5}, "all"),
        ({"at_least": 1, "at_most": "any"}, "all"),
        ({"at_most": Arcs.as_many_as("parcels")}, 3),
        ({"count": Arcs.as_many_as("parcels")}, 1),
        ({"passes_on": "parcels"}, 1),
        ({"passes_on": "parcels", "count": 1}, 3),
        ({"passes_on": "parcels", "at_least": 1}, 3),
    ])
    def test_one_token_none_or_several_builds(self, declared, count):
        a_net(a_function(None, count), [Arcs.output("out", "Out", **declared)], count=count, Out=list[int])

    @pytest.mark.parametrize("declared", [{"count": Arcs.as_many_as("parcels")}, {"passes_on": "parcels"}])
    def test_a_number_that_follows_a_take_of_all_is_left_to_the_landing(self, declared):
        a_net(a_function(None), [Arcs.output("out", "Out", **declared)], Out=list[int])

    @pytest.mark.parametrize("place_type", [Parcel, Any, list[int] | str, Optional[list[int] | str], Sequence[int],
                                            tuple[int, ...]])
    def test_a_place_that_does_not_hold_lists_takes_any_number(self, place_type):
        a_net(a_function(Any), [Arcs.output("out", "Out", count=2)], Out=place_type)


# --- C: checked as a firing lands ---------------------------------------------------------------


def take_one(parcel: Parcel):
    return parcel


def moved(function, outputs: list[OutputArc], *, held: Optional[list] = None, count: Any = 1) -> Net:
    """``In -Move-> Out, Rest``, ``parcels`` taking ``count`` from ``In``, 1 for one
    token, handed as itself, annotated on ``function`` to agree, the rest declared
    by ``outputs``."""
    function.__annotations__ = {"parcels": Parcel if count == 1 else list[Parcel]}
    return NetOperations.build([
        Place("In", Parcel, held if held is not None else parcels(1, 2, 3)),
        Place("Out", Parcel), Place("Rest", Parcel),
        Transition("Move", function, inputs=[Arcs.take("parcels", "In", list_of=None if count == 1 else count)],
                   outputs=outputs),
    ])


class TestTheNumberAlongAnArc:

    @pytest.mark.parametrize("result", [
        Results(), Results(out=None), Results(out=[]), None,
    ], ids=["left out", "given None", "an empty list", "None"])
    def test_no_token_along_an_arc_of_one_fails_the_firing(self, result):
        net = moved(lambda parcels: result, [Arcs.output("out", "Out")])
        fails_as_it_lands(
            net,
            "transition 'Move': output arc 'out' to 'Out' declares no number, so it carries one token for each "
            "firing, and this firing produced 0 along it: to let it carry another number, declare a count, or a "
            "range: at_least=0, at_most=1 for none or one (Arcs.output)",
        )

    @pytest.mark.parametrize("result", [
        Results(), Results(out=None), Results(out=[]), None,
    ], ids=["left out", "given None", "an empty list", "None"])
    def test_no_token_along_an_arc_that_allows_none_lands_nothing(self, result):
        net = moved(lambda parcels: result, [Arcs.output("out", "Out", at_least=0, at_most=1)])
        fire(net)
        assert net.place("Out").tokens == [] and net.place("In").tokens == parcels(2, 3)

    def test_a_result_routed_by_type_to_another_arc_gives_this_one_none(self):
        def either(parcel: Parcel):
            return parcel if parcel.id % 2 else parcel.id

        def built(declared: dict) -> Net:
            return NetOperations.build([
                Place("In", Parcel, parcels(1, 2)), Place("Out", Parcel), Place("Ids", int),
                Transition("Move", either, inputs=[Arcs.take("parcel", "In")],
                           outputs=[Arcs.output("out", "Out", **declared), Arcs.output("ids", "Ids", **declared)]),
            ])

        fails_as_it_lands(built({}), "output arc 'ids' to 'Ids' declares no number", "produced 0 along it")
        net = built({"at_least": 0, "at_most": 1})
        asyncio.run(fire_and_land(net, times=2))
        assert net.place("Out").tokens == parcels(1) and net.place("Ids").tokens == [2]

    def test_a_placement_function_that_names_another_arc_gives_this_one_none(self):
        def built(declared: dict) -> Net:
            return NetOperations.build([
                Place("In", Parcel, parcels(1)), Place("Out", Parcel), Place("Rest", Parcel),
                Transition("Move", take_one, placement_function=Placements.function(
                               lambda parcel: Placement([("rest", parcel)]), name="to_rest"),
                           inputs=[Arcs.take("parcel", "In")],
                           outputs=[Arcs.output("out", "Out", **declared), Arcs.output("rest", "Rest", **declared)]),
            ])

        fails_as_it_lands(built({}), "output arc 'out' to 'Out' declares no number", "produced 0 along it")
        net = built({"at_least": 0, "at_most": 1})
        fire(net)
        assert net.place("Rest").tokens == parcels(1)

    def test_more_than_one_token_along_an_arc_of_one_fails_the_firing(self):
        fails_as_it_lands(
            moved(lambda parcels: parcels, [Arcs.output("out", "Out")], count=2),
            "output arc 'out' to 'Out' declares no number, so it carries one token for each firing, and this "
            "firing produced 2 along it",
        )

    @pytest.mark.parametrize("produced, lands", [(1, False), (2, True), (3, False)])
    def test_an_exact_count(self, produced, lands):
        net = moved(lambda parcels: [Parcel(id=10 + n) for n in range(produced)], [Arcs.output("out", "Out", count=2)])
        if lands:
            fire(net)
            assert net.place("Out").tokens == parcels(10, 11)
        else:
            fails_as_it_lands(
                net, f"output arc 'out' to 'Out' declares 2 for each firing, and this firing produced {produced} "
                     f"along it: to let it carry another number, declare a range: at_least and at_most",
            )

    @pytest.mark.parametrize("produced, lands", [(0, False), (1, True), (2, True), (3, False)])
    def test_a_range(self, produced, lands):
        net = moved(lambda parcels: [Parcel(id=10 + n) for n in range(produced)],
                    [Arcs.output("out", "Out", at_least=1, at_most=2)])
        if lands:
            fire(net)
            assert len(net.place("Out").tokens) == produced
        elif produced == 0:
            fails_as_it_lands(net, "declares 1..2 for each firing, and this firing produced 0 along it: to let it "
                                   "carry fewer, declare a lower at_least, 0 for none")
        else:
            fails_as_it_lands(net, "declares 1..2 for each firing, and this firing produced 3 along it: to let it "
                                   "carry more, declare a higher at_most, or at_most=\"any\"")

    def test_a_range_of_any_number(self):
        net = moved(lambda parcels: [Parcel(id=10 + n) for n in range(40)], [Arcs.output("out", "Out", at_most="any")])
        fire(net)
        assert len(net.place("Out").tokens) == 40

    @pytest.mark.parametrize("made, lands", [(2, False), (3, True), (4, False)])
    def test_as_many_as_an_input_arc_took(self, made, lands):
        net = moved(lambda parcels: [Parcel(id=10 + n) for n in range(made)],
                    [Arcs.output("out", "Out", count=Arcs.as_many_as("parcels"))], count="all")
        if lands:
            fire(net)
            assert net.place("Out").tokens == parcels(10, 11, 12)
        else:
            fails_as_it_lands(net, f"output arc 'out' to 'Out' declares as many as parcels, 3 here for each firing, "
                                   f"and this firing produced {made} along it")

    @pytest.mark.parametrize("made, lands", [(0, True), (3, True), (4, False)])
    def test_up_to_as_many_as_an_input_arc_took(self, made, lands):
        net = moved(lambda parcels: [Parcel(id=10 + n) for n in range(made)],
                    [Arcs.output("out", "Out", at_most=Arcs.as_many_as("parcels"))], count="all")
        if lands:
            fire(net)
            assert len(net.place("Out").tokens) == made
        else:
            fails_as_it_lands(net, "declares 0..as many as parcels, 3 here for each firing, and this firing produced 4")

    def test_a_split_of_what_an_arc_took(self):
        """``Dispatch Truck``'s two arcs: some parcels passed on, the rest new."""
        def split(parcels: list[Parcel]) -> Results:
            return Results(out=[PassOn(p) for p in parcels if p.id % 2], rest=[p for p in parcels if not p.id % 2])

        net = moved(split, [
            Arcs.output("out", "Out", passes_on="parcels", at_least=0),
            Arcs.output("rest", "Rest", at_most=Arcs.as_many_as("parcels")),
        ], held=parcels(1, 2, 3, 4, 5), count="all")
        ids = net.place("In").token_ids
        fire(net)
        assert net.place("Out").tokens == parcels(1, 3, 5) and net.place("Out").token_ids == ids[0::2]
        assert net.place("Rest").tokens == parcels(2, 4) and not set(net.place("Rest").token_ids) & set(ids)


class TestPassingOn:

    def test_every_token_an_arc_that_passes_on_carries_is_one_its_input_arc_took(self):
        net = moved(lambda parcels: [PassOn(p) for p in parcels], [Arcs.output("out", "Out", passes_on="parcels")],
                    count=2)
        ids = net.place("In").token_ids
        fire(net)
        assert net.place("Out").token_ids == ids[:2] and net.place("In").token_ids == ids[2:]

    def test_an_arc_that_passes_on_and_declares_nothing_else_carries_all_its_input_arc_took(self):
        net = moved(lambda parcels: [PassOn(parcels[0])], [Arcs.output("out", "Out", passes_on="parcels")], count=2)
        fails_as_it_lands(net, "output arc 'out' to 'Out' declares as many as parcels, 2 here for each firing, and "
                               "this firing produced 1 along it")

    @pytest.mark.parametrize("result", [
        [Parcel(id=7)], Results(out=Parcel(id=7)), Parcel(id=7),
    ], ids=["in a list", "by name", "by type"])
    def test_a_new_token_along_an_arc_that_passes_on_fails_the_firing(self, result):
        net = moved(lambda parcels: result, [Arcs.output("out", "Out", passes_on="parcels", at_least=0)])
        fails_as_it_lands(
            net, "transition 'Move': output arc 'out' to 'Out' passes on the tokens of input arc 'parcels', but the "
                 "firing gave it a new token: return PassOn(token) of a token that arc took, or declare no passes_on "
                 "for new tokens",
        )

    def test_a_token_another_input_arc_took_along_an_arc_that_passes_on_fails_the_firing(self):
        def swap(first: Parcel, second: Parcel) -> Results:
            return Results(one=PassOn(second), two=PassOn(first))

        net = NetOperations.build([
            Place("A", Parcel, parcels(1)), Place("B", Parcel, parcels(2)),
            Place("One", Parcel), Place("Two", Parcel),
            Transition("Swap", swap, inputs=[Arcs.take("first", "A"), Arcs.take("second", "B")], outputs=[
                Arcs.output("one", "One", passes_on="first"), Arcs.output("two", "Two", passes_on="second"),
            ]),
        ])
        fails_as_it_lands(
            net, "transition 'Swap': output arc 'one' to 'One' passes on the tokens of input arc 'first', but the "
                 "firing passed on along it a token input arc 'second' took: a token is passed on only along the arc "
                 "that declares its input arc",
        )

    @pytest.mark.parametrize("declared", [{}, {"at_least": 0, "at_most": "any"}, {"count": 1}])
    def test_a_token_passed_on_along_an_arc_that_does_not_pass_on_fails_the_firing(self, declared):
        net = moved(lambda parcels: [PassOn(parcels[0])], [Arcs.output("out", "Out", **declared)], count=2)
        fails_as_it_lands(
            net, "transition 'Move': output arc 'out' to 'Out' does not declare passing on, but the firing passed on "
                 "along it a token input arc 'parcels' took: declare passes_on='parcels' on the arc (Arcs.output), "
                 "or return a new token",
        )

    def test_one_object_handed_for_two_input_arcs_stands_for_the_token_of_the_arc_passed_on(self):
        """``1`` is one object to Python, taken by both arcs: each arc that passes
        on gets the token its own input arc took, whichever arc is declared first."""
        def both(a: int, b: int) -> Results:
            return Results(from_b=PassOn(b), from_a=PassOn(a))

        net = NetOperations.build([
            Place("A", int, [1]), Place("B", int, [1]), Place("FromB", int), Place("FromA", int),
            Transition("Both", both, inputs=[Arcs.take("a", "A"), Arcs.take("b", "B")], outputs=[
                Arcs.output("from_b", "FromB", passes_on="b"), Arcs.output("from_a", "FromA", passes_on="a"),
            ]),
        ])
        [a_id], [b_id] = net.place("A").token_ids, net.place("B").token_ids
        fire(net)
        assert net.place("FromB").token_ids == (b_id,) and net.place("FromA").token_ids == (a_id,)

    def test_a_token_passed_on_into_a_port_of_another_net_takes_its_id_and_its_arc_still_passes_on(self):
        from petritype import Port, SubnetPlace

        def entered(declared: dict) -> Net:
            return NetOperations.build([
                Place("Door", Parcel, parcels(1)),
                SubnetPlace("Level", NetOperations.build([Place("Lobby", Parcel, port=True)])),
                Transition("Enter", lambda parcel: PassOn(parcel), inputs=[Arcs.take("parcel", "Door")],
                           outputs=[Arcs.output("lobby", Port("Level", "Lobby"), **declared)]),
            ])

        net = entered({"passes_on": "parcel"})
        level = net.subnet("Level")
        assert level is not None
        theirs = level.next_token_id
        fire(net)
        assert level.place("Lobby").tokens == parcels(1) and level.place("Lobby").token_ids == (theirs,)
        fails_as_it_lands(entered({}), "does not declare passing on")


# --- D: the drawing -----------------------------------------------------------------------------


class TestTheDrawing:

    @pytest.fixture(autouse=True)
    def _needs_rustworkx(self):
        pytest.importorskip("rustworkx")

    @pytest.mark.parametrize("declared, takes, label", [
        ({}, None, None),
        ({"count": 1}, None, None),
        ({"count": 3}, None, "3"),
        ({"count": Arcs.as_many_as("parcels")}, None, "as many as parcels"),
        ({"at_least": 0, "at_most": 1}, None, "0..1"),
        ({"at_least": 2, "at_most": 12}, None, "2..12"),
        ({"at_least": 1, "at_most": "any"}, None, "1..any"),
        ({"at_most": Arcs.as_many_as("parcels")}, None, "0..as many as parcels"),
        ({"passes_on": "parcels"}, "all", "passes on parcels"),
        ({"passes_on": "parcels"}, "one", "passes on parcels"),
        ({"passes_on": "parcels", "count": Arcs.as_many_as("parcels")}, "all", "passes on parcels"),
        ({"passes_on": "parcels", "at_least": 0}, "all", "passes on parcels\n0..as many as parcels"),
        ({"passes_on": "parcels", "count": 1}, "all", "passes on parcels\n1"),
        ({"passes_on": "parcels", "count": 1}, 2, "passes on parcels\n1"),
        ({"passes_on": "parcels", "count": 1}, "one", "passes on parcels"),
        ({"passes_on": "parcels", "count": 1}, 1, "passes on parcels"),
        ({"passes_on": "parcels", "count": 2}, 2, "passes on parcels\n2"),
        ({"passes_on": "parcels", "at_least": 0, "at_most": 1}, "all", "passes on parcels\n0..1"),
        ({"passes_on": "parcels", "at_least": 0, "at_most": 1}, "one", "passes on parcels\n0..1"),
    ])
    def test_the_words_at_the_head_of_an_output_arc(self, declared, takes, label):
        """A count of 1 is the default, and is not written, on an arc that passes
        nothing on, and on one that passes on the tokens of an arc that takes a
        fixed 1, as one token or as a list of one (``takes`` "one" and 1); only the
        input arc tells which."""
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks

        arc = Arcs.output("out", "Out", **declared)
        taken = None if takes is None else Arcs.take("parcels", "Dock", list_of=None if takes == "one" else takes)
        assert ArcMarks.output_label(arc, taken) == label
        expected = {} if label is None else {"headlabel": '"' + label.replace("\n", "\\n") + '"'}
        assert ArcMarks.of_output(arc, taken) == expected
        if arc.passes_on is None or arc.count != 1:
            assert ArcMarks.output_label(arc) == label and ArcMarks.of_output(arc) == expected

    def test_a_count_of_one_on_an_arc_that_passes_on_needs_the_arc_it_passes_on(self):
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks

        arc = Arcs.output("out", "Out", passes_on="parcels", count=1)
        with pytest.raises(ValueError, match="does not take a fixed 1: give passes_on_arc"):
            ArcMarks.output_label(arc)
        with pytest.raises(ValueError, match="passes on the tokens of input arc 'parcels', not of 'parcel'"):
            ArcMarks.of_output(arc, Arcs.take("parcel", "Spare"))

    def test_both_drawings_write_them(self, monkeypatch):
        from petritype.plotting.rustworkx_graph import RustworkxGraph, RustworkxOutputArcData
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks, RustworkxToGraphviz
        from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

        net = a_drawn_net()
        _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        captured = {}
        monkeypatch.setattr(RustworkxToGraphviz, "draw", lambda pydigraph, **attrs: captured.update(attrs))
        pydigraph = RustworkxGraph.from_net(net)
        SimpleGraphvizVisualization.graph(pydigraph)
        outputs = [data for _s, _t, data in pydigraph.weighted_edge_list() if isinstance(data, RustworkxOutputArcData)]
        assert len(outputs) == 3
        inputs = {arc.name: arc for arc in net.transitions[0].inputs}
        for data in outputs:
            assert data.passes_on_arc == (inputs[data.arc.passes_on] if data.arc.passes_on is not None else None)
            assert captured["edge_attr_fn"](data) == ArcMarks.of_output(data.arc, data.passes_on_arc)
            assert arc_attrs(data) == {"color": "black", "penwidth": "1", **ArcMarks.of_output(data.arc, data.passes_on_arc)}
        (back,) = [data for data in outputs if data.arc.name == "back"]
        assert captured["edge_attr_fn"](back)["headlabel"] == arc_attrs(back)["headlabel"] == '"passes on parcel"'

    def test_graphviz_draws_the_words(self):
        import json
        import shutil
        import subprocess

        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        if shutil.which("dot") is None:
            pytest.skip("Graphviz is not installed")
        net = a_drawn_net()
        _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), None, arc_attrs)
        result = subprocess.run(["dot", "-Tjson"], input=source.encode(), capture_output=True, check=True)
        assert b"Warning" not in result.stderr, result.stderr
        labels = sorted(edge["headlabel"] for edge in json.loads(result.stdout)["edges"] if "headlabel" in edge)
        assert labels == ["0..as many as parcels", "passes on parcel", "passes on parcels\\n0..as many as parcels"]


def a_drawn_net() -> Net:
    """``back`` passes on the one parcel ``parcel`` takes, with a count of 1: the
    default there, so drawn as ``passes on parcel`` alone."""
    def split(parcels: list[Parcel], parcel: Parcel) -> Results:
        return Results(out=[PassOn(p) for p in parcels], rest=[], back=PassOn(parcel))

    return a_net(split, [
        Arcs.output("out", "Out", passes_on="parcels", at_least=0),
        Arcs.output("rest", "Rest", at_most=Arcs.as_many_as("parcels")),
        Arcs.output("back", "Back", passes_on="parcel", count=1),
    ])


type MaybeInt = Optional[int]
type IntOrStr = int | str
type Nothing = None
type MaybePassParcel = Optional[PassOn[Parcel]]


class TestTypeAliasReturnAnnotations:

    def test_optional_alias_return_fits_zero_or_one_arc(self):
        def function(x: int) -> MaybeInt:
            return None

        net = NetOperations.build([
            Place("In", int, [1]),
            Place("Out", MaybeInt),
            Transition(
                "T", function,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out", at_least=0, at_most=1)],
                inline=True,
            ),
        ])
        fire(net)
        assert list(net.place("Out").tokens) == []

    def test_union_alias_return_routes_across_two_output_places(self):
        def function(x: int) -> IntOrStr:
            return "ok" if x > 0 else x

        net = NetOperations.build([
            Place("In", int, [1]),
            Place("Nums", int),
            Place("Words", str),
            Transition(
                "T", function,
                inputs=[Arcs.take("x", "In")],
                outputs=[
                    Arcs.output("n", "Nums", at_least=0, at_most=1),
                    Arcs.output("w", "Words", at_least=0, at_most=1),
                ],
                inline=True,
            ),
        ])
        fire(net)
        assert list(net.place("Words").tokens) == ["ok"]

    def test_none_alias_return_refused_for_required_non_none_arc(self):
        def function(x: int) -> Nothing:
            return None

        with pytest.raises(TypeError, match="return annotation is None"):
            NetOperations.build([
                Place("In", int, [1]),
                Place("Out", int),
                Transition(
                    "T", function,
                    inputs=[Arcs.take("x", "In")],
                    outputs=[Arcs.output("out", "Out")],
                    inline=True,
                ),
            ])

    def test_optional_pass_on_alias_fits_zero_or_one_pass_on_arc(self):
        def function(parcel: Parcel) -> MaybePassParcel:
            return PassOn(parcel)

        net = NetOperations.build([
            Place("In", Parcel, parcels(1)),
            Place("Out", Parcel),
            Transition(
                "T", function,
                inputs=[Arcs.take("parcel", "In")],
                outputs=[Arcs.output("out", "Out", passes_on="parcel", at_least=0, at_most=1)],
                inline=True,
            ),
        ])
        orig_id = net.place("In").token_ids[0]
        fire(net)
        assert net.place("Out").token_ids == (orig_id,)
