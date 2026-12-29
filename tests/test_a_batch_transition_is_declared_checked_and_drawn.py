"""A batch transition's declaration: ``batch``, a least ``batch_at_least`` (1
unless declared) and a most ``batch_at_most`` (any unless declared), either bound
alone declaring it. Refused when it is built: a bound that is not a whole number from
1 to 2^63 - 1, a least above the most, a bound beside ``batch=False``; and, on a batch
transition, an arc that takes all, a reach entry, an arc that takes a number and
declares no list, and no arc that takes a number. When the net is built its places'
limits are judged with every number multiplied by the least, and a return
annotation of one token along an output arc is refused, since a batch firing gives
a list along every output arc. ``same_key`` pairs arcs that declare a list of 1, or
such an arc with a read arc of one token. Drawn as a row in the transition's box."""

from typing import Any, Optional

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, Guards, Net, NetJson, NetOperations, Parameter, PassOn, Place, QuantitativePlace, Templates, Transition,
)
from petritype.core.serialisation import JsonForm
from petritype.plotting.rustworkx_to_graphviz import NodeLabel


def react(h: list[str], o: list[str]) -> list[str]:
    return ["w"] * (2 * len(o))


def transition(function: Any = react, inputs: Optional[list] = None, **declared: Any) -> Transition:
    """``React``: ``h`` 2 from ``H2`` and ``o`` 1 from ``O2``, each a list, ``w`` 2
    into ``Water``, declaring ``declared``."""
    return Transition(
        "React", function,
        inputs=inputs if inputs is not None else [Arcs.take("h", "H2", list_of=2), Arcs.take("o", "O2", list_of=1)],
        outputs=[Arcs.output("w", "Water", count=2)], **declared,
    )


def chemistry(react_transition: Transition, *, capacity: Optional[int] = None, h2_capacity: Optional[int] = None,
              enzyme_capacity: Optional[int] = None):
    return NetOperations.build([
        Place("H2", str, capacity=h2_capacity), Place("O2", str), Place("Water", str, capacity=capacity),
        Place("Enzyme", str, capacity=enzyme_capacity), react_transition,
    ])


class TestTheDeclaration:

    def test_batch_alone_declares_it_with_a_least_of_1_and_any_most(self):
        built = transition(batch=True)
        assert (built.batch, built.batch_at_least, built.batch_at_most) == (True, 1, None)

    def test_either_bound_alone_declares_it(self):
        assert (transition(batch_at_least=5).batch, transition(batch_at_least=5).batch_at_least) == (True, 5)
        at_most = transition(batch_at_most=10)
        assert (at_most.batch, at_most.batch_at_least, at_most.batch_at_most) == (True, 1, 10)

    def test_a_transition_that_declares_none_reads_no_batch(self):
        plain = transition()
        assert (plain.batch, plain.batch_at_least, plain.batch_at_most) == (False, None, None)

    @pytest.mark.parametrize("bound", ["batch_at_least", "batch_at_most"])
    @pytest.mark.parametrize("value", [0, -1, 1.5, True, "2"])
    def test_a_bound_that_is_not_a_whole_number_of_1_or_more_is_refused(self, bound, value):
        with pytest.raises(ValueError) as refused:
            transition(**{bound: value})
        assert f"the {bound} of transition 'React' is {value!r}; it is a whole number, 1 or more:" in str(refused.value)

    @pytest.mark.parametrize("inputs", [None, [Arcs.take("water", "Tank", amount=1.0)]], ids=["tokens", "an amount"])
    @pytest.mark.parametrize("bound, what", [("batch_at_least", "the fewest"), ("batch_at_most", "the most")])
    def test_a_bound_past_the_most_times_a_firing_may_be_is_refused(self, bound, what, inputs):
        """With an arc of an amount and without (``rules/firing.md`` 29, 34)."""
        most = 9223372036854775807
        assert getattr(transition(inputs=inputs, **{bound: most}), bound) == most
        with pytest.raises(ValueError) as refused:
            transition(inputs=inputs, **{bound: most + 1})
        [told] = refused.value.errors()
        assert told["msg"] == (
            f"Value error, the {bound} of transition 'React' is 9223372036854775808; it is a whole number, "
            f"9223372036854775807 or less: {what} times one batch firing does its transition"
        )

    def test_a_bound_too_long_to_write_out_is_refused_by_its_size(self):
        with pytest.raises(ValueError, match="it is a whole number, 9223372036854775807 or less: the most times"):
            transition(batch_at_most=10**5000)

    def test_both_bounds_past_it_are_told_at_once_with_every_other_reason(self):
        with pytest.raises(ValueError) as refused:
            transition(batch_at_least=2**63, batch_at_most=2**63 + 1, tries=0)
        [told] = refused.value.errors()
        assert [fault.split(" of ")[0] for fault in told["msg"].removeprefix("Value error, ").split("; also, ")] == [
            "the batch_at_least", "the batch_at_most", "the tries",
        ]

    def test_a_net_that_arrives_or_is_loaded_with_such_a_bound_is_refused(self):
        """Its template builds it, with what the form gives, so it is refused as any net built is."""
        def works(least: int):
            return NetOperations.build([
                QuantitativePlace("Tank", kind="real"), Place("Water", str),
                transition(lambda water: ["w"], [Arcs.take("water", "Tank", amount=1.0)], batch_at_least=least),
            ], params={"least": least}, template="Water Works")

        Templates.register("Water Works", works)
        try:
            form = NetJson.save(Templates.build("Water Works", {"least": 3}))
            assert NetJson.restore(form).transition_named("React").batch_at_least == 3
            form["params"]["least"] = 2**63
            said = "the batch_at_least of transition 'React' is 9223372036854775808; it is a whole number, 9223372036854775807 or less"
            for arrives in (NetJson.restore, lambda form: NetOperations.build([
                Place("Yard", Net, [JsonForm.decode(Net, form)], nested=True),
            ])):
                with pytest.raises(ValueError, match=said):
                    arrives(form)
        finally:
            Templates.forget("Water Works")

    def test_a_bound_from_a_net_parameter_is_refused(self):
        with pytest.raises(ValueError) as refused:
            transition(batch_at_most=Parameter("most"))
        assert "it is a whole number, 1 or more, never a net parameter" in str(refused.value)

    def test_a_least_above_the_most_is_refused(self):
        with pytest.raises(ValueError) as refused:
            transition(batch_at_least=5, batch_at_most=3)
        assert (
            "transition 'React' declares batch_at_least=5 above batch_at_most=3; the fewest times one batch firing "
            "does its transition is no more than the most"
        ) in str(refused.value)

    def test_a_bound_beside_a_batch_that_says_no_is_refused(self):
        with pytest.raises(ValueError) as refused:
            transition(batch=False, batch_at_least=2)
        assert (
            "transition 'React' declares batch=False beside batch_at_least=2; a bound declares batch firing, so "
            "leave batch out or declare it True"
        ) in str(refused.value)
        with pytest.raises(ValueError):
            transition(batch_at_most=4).model_copy(update={"batch": False})

    def test_a_batch_that_is_not_true_or_false_is_refused(self):
        with pytest.raises(ValueError, match="the batch of transition 'React' is 1; it is True or False"):
            transition(batch=1)

    def test_a_change_to_batch_false_builds_a_transition_that_does_not_fire_in_batches(self):
        changed = transition(batch=True).model_copy(update={"batch": False})
        assert (changed.batch, changed.batch_at_least) == (False, None)


class TestRefusedOnABatchTransition:

    def test_an_arc_that_takes_all(self):
        with pytest.raises(ValueError) as refused:
            transition(inputs=[Arcs.take("h", "H2", list_of="all"), Arcs.take("o", "O2", list_of=1)], batch=True)
        assert "transition 'React' fires in batches, but input arc 'h' takes all;" in str(refused.value)

    def test_a_reach_entry(self):
        with pytest.raises(ValueError) as refused:
            transition(inputs=[Arcs.take("h", "H2", list_of=1, reaches=["Seats"])], batch=True)
        assert "transition 'React' fires in batches, but input arc 'h' declares a reach;" in str(refused.value)

    def test_an_arc_that_takes_a_number_and_declares_no_list(self):
        with pytest.raises(ValueError) as refused:
            transition(inputs=[Arcs.take("h", "H2", list_of=2), Arcs.take("o", "O2")], batch=True)
        assert (
            "transition 'React' fires in batches, but input arc 'o' takes one token and declares no list;"
        ) in str(refused.value)

    def test_no_arc_that_takes_a_number(self):
        with pytest.raises(ValueError) as refused:
            transition(inputs=[Arcs.read("h", "H2", list_of=2)], batch=True)
        assert "transition 'React' fires in batches, but none of its input arcs takes a number of tokens;" in str(
            refused.value,
        )

    def test_a_transition_that_does_not_fire_in_batches_is_refused_none_of_these(self):
        transition(inputs=[Arcs.take("h", "H2", list_of="all"), Arcs.take("o", "O2")])


class TestLimitsJudgedAtItsLeast:

    def test_an_output_arc_whose_number_at_the_least_no_room_could_hold_is_refused(self):
        with pytest.raises(ValueError) as refused:
            chemistry(transition(batch_at_least=6), capacity=10)
        assert (
            "output arc 'w' of transition 'React' to 'Water' carries 12 tokens at its least of 6 times, but its "
            "place has a capacity of 10"
        ) in str(refused.value)
        chemistry(transition(batch_at_least=5), capacity=10)

    def test_a_take_whose_number_at_the_least_no_place_could_hold_is_refused(self):
        with pytest.raises(ValueError) as refused:
            chemistry(transition(batch_at_least=6), h2_capacity=10)
        assert "takes 2 tokens each time, 12 at its least of 6 times, but its place has a capacity of 10" in str(
            refused.value,
        )
        chemistry(transition(batch_at_least=5), h2_capacity=10)

    def test_arcs_that_take_from_one_place_whose_numbers_at_the_least_no_place_could_hold_are_refused(self):
        def function(h: list[str], g: list[str]) -> list[str]:
            return []

        def built(least: int):
            return NetOperations.build([
                Place("H2", str, capacity=10), Place("Water", str),
                Transition("React", function, inputs=[Arcs.take("h", "H2", list_of=2), Arcs.take("g", "H2", list_of=1)],
                           outputs=[Arcs.output("w", "Water")], batch_at_least=least),
            ])

        with pytest.raises(ValueError) as refused:
            built(4)
        assert "take 3 tokens together, 2 and 1 each time, 12 at its least of 4 times, but their place has a " \
            "capacity of 10" in str(refused.value)
        built(3)

    def test_a_read_arc_reads_once_so_its_number_is_not_multiplied(self):
        reads = [Arcs.take("h", "H2", list_of=2), Arcs.take("o", "O2", list_of=1), Arcs.read("e", "Enzyme")]

        def function(h: list[str], o: list[str], e: str) -> list[str]:
            return react(h, o)

        chemistry(transition(function, inputs=reads, batch_at_least=3), enzyme_capacity=1)


class Parcel(BaseModel):
    zone: str


class TestTheReturnAnnotation:

    def build(self, function: Any, **output: Any):
        return NetOperations.build([
            Place("In", Parcel), Place("Out", Parcel),
            Transition("Move", function, inputs=[Arcs.take("parcel", "In", list_of=1)],
                       outputs=[Arcs.output("out", "Out", **output)], batch=True),
        ])

    def test_one_token_along_an_output_arc_is_refused(self):
        def move(parcel: list[Parcel]) -> Parcel:
            return parcel[0]

        with pytest.raises(TypeError) as refused:
            self.build(move)
        assert (
            "transition 'Move' returns Parcel along output arc 'out' to 'Out': one token, but the transition "
            "fires in batches, and a batch firing gives a list along every output arc, the tokens of all its times. "
            "Annotate the return as list[Parcel]"
        ) in str(refused.value)

    def test_none_or_one_token_along_an_output_arc_is_refused(self):
        def move(parcel: list[Parcel]) -> Optional[Parcel]:
            return None

        with pytest.raises(TypeError, match="none or one token, but the transition fires in batches"):
            self.build(move, at_least=0, at_most=1)

    def test_a_list_is_asked_for_along_an_arc_of_one_token_a_time(self):
        def move(parcel: list[Parcel]) -> list[Parcel]:
            return parcel

        self.build(move)

    def test_tokens_passed_on_are_a_list_of_pass_on(self):
        def move(parcel: list[Parcel]) -> PassOn[Parcel]:
            return PassOn(parcel[0])

        with pytest.raises(TypeError, match=r"Annotate the return as list\[PassOn\[T\]\]"):
            self.build(move, passes_on="parcel")

        def moved(parcel: list[Parcel]) -> list[PassOn[Parcel]]:
            return [PassOn(each) for each in parcel]

        self.build(moved, passes_on="parcel")


def lists(parcel: list[Parcel], van: list[Parcel], tag: list[str]) -> list[Parcel]:
    return parcel


def with_a_van(parcel: list[Parcel], van: Parcel, tag: list[str]) -> list[Parcel]:
    return parcel


def two_read(parcel: Parcel, van: Parcel, tag: list[str]) -> list[Parcel]:
    return [parcel]


class TestSameKeyOnABatchTransition:

    def build(self, function: Any, first: Any, second: Any):
        return NetOperations.build([
            Place("Parcels", Parcel, keys=("zone",)), Place("Vans", Parcel, keys=("zone",)), Place("Tags", str),
            Place("Out", Parcel),
            Transition("Ship", function, inputs=[first, second, Arcs.take("tag", "Tags", list_of=1)],
                       outputs=[Arcs.output("out", "Out")],
                       guard=Guards.same_key(("parcel", "zone"), ("van", "zone")), batch=True),
        ])

    def test_it_pairs_arcs_of_a_list_of_1_or_one_with_a_read_arc_of_one_token(self):
        self.build(lists, Arcs.take("parcel", "Parcels", list_of=1), Arcs.take("van", "Vans", list_of=1))
        self.build(with_a_van, Arcs.take("parcel", "Parcels", list_of=1), Arcs.read("van", "Vans"))

    def test_an_arc_of_a_list_of_another_number_is_refused(self):
        with pytest.raises(ValueError) as refused:
            self.build(lists, Arcs.take("parcel", "Parcels", list_of=2), Arcs.take("van", "Vans", list_of=1))
        assert (
            "the guard of transition 'Ship' pairs arc 'parcel' by key 'zone', which declares list_of=2; on a "
            "transition that fires in batches same_key pairs an arc that takes list_of=1 with another such arc, or "
            "with a read arc of one token, which declares no list"
        ) in str(refused.value)

    def test_two_read_arcs_of_one_token_are_refused(self):
        with pytest.raises(ValueError, match="pairs arc 'parcel' by key 'zone', which reads and declares no list"):
            self.build(two_read, Arcs.read("parcel", "Parcels"), Arcs.read("van", "Vans"))

    def test_a_read_arc_that_declares_a_list_is_refused(self):
        with pytest.raises(ValueError, match="pairs arc 'van' by key 'zone', which reads and declares list_of=1"):
            self.build(lists, Arcs.take("parcel", "Parcels", list_of=1), Arcs.read("van", "Vans", list_of=1))

    def test_an_arc_of_all_is_refused(self):
        with pytest.raises(ValueError, match="pairs arc 'van' by key 'zone', which reads and declares list_of='all'"):
            self.build(lists, Arcs.take("parcel", "Parcels", list_of=1), Arcs.read("van", "Vans", list_of="all"))


class TestDrawn:

    @pytest.mark.parametrize(("declared", "row"), [
        ({"batch": True}, "batch"),
        ({"batch_at_least": 5}, "batch 5..any"),
        ({"batch_at_most": 10}, "batch 1..10"),
        ({"batch_at_least": 5, "batch_at_most": 10}, "batch 5..10"),
    ])
    def test_a_row_in_the_transition_s_box(self, declared, row):
        assert NodeLabel.default_transition(transition(**declared)) == f"React\n{row}\n(react)"

    def test_the_tooltip_says_what_the_row_is(self):
        assert NodeLabel.transition_tooltip(transition(batch_at_least=5, batch_at_most=10)).split("\\n")[1] == (
            "batch 5..10: batch firing: one firing does its transition as many times as its tokens and limits "
            "allow, 5 at least and 10 at most"
        )

    def test_nothing_is_drawn_for_a_transition_that_does_not_fire_in_batches(self):
        assert NodeLabel.default_transition(transition()) == "React\n(react)"
