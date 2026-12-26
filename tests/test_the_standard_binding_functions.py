"""The three standard binding functions (``binding_function_rules`` 23 to 25): each
chooses among the free tokens of the arcs of all it decides, oldest first, and never
waits for one in use; its answer is judged as a designer's is, and always fits.

- ``BindingFunctions.as_much_as_fits(name, least=, most=)`` decides one arc of all:
  the most the engine accepts there, up to ``most``, and nothing can move below
  ``least``, which defaults to the arc's ``at_least``. Either bound may be a net
  parameter.
- ``BindingFunctions.declaration_order(*arcs)``: in declaration order each takes as
  much as fits, leaving the later ones their leasts.
- ``BindingFunctions.even_shares(*arcs)``: each first gets its least, then the room
  left is dealt one token at a time in declaration order to each arc that can take
  more.

The last two decide the arcs of all named, every one of the transition's where none
is named. Worked example 1 of the rules is here: ``Merge`` passes on all of ``A``
(a1 to a3) and all of ``B`` (b1 to b4), at least 1 of each, into ``C``, whose
capacity is 5."""

import re
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunction, BindingFunctions, Filters, HeldBack, Launched, Net, NetOperations, NotEnabledError,
    Parameter, PassOn, Place, QuantitativePlace, Results, Transition, TransitionStatuses,
)
from petritype.core.net_components import Bindings, KeptAnswers, NetParams


def merge(a: list[str], b: list[str]) -> Results:
    return Results(from_a=[PassOn(token) for token in a], from_b=[PassOn(token) for token in b])


def merging(binding: Optional[BindingFunction], c: tuple[str, ...] = (), b_first: bool = False,
            params: Optional[dict[str, Any]] = None, least: int = 1, a_least: Optional[int] = None) -> Net:
    a = Arcs.take("a", "A", list_of="all", at_least=least if a_least is None else a_least)
    b = Arcs.take("b", "B", list_of="all", at_least=least)
    return NetOperations.build([
        Place("A", str, ["a1", "a2", "a3"]), Place("B", str, ["b1", "b2", "b3", "b4"]),
        Place("C", str, list(c), capacity=5),
        Transition(
            "Merge", merge, inline=True, binding_function=binding, inputs=[b, a] if b_first else [a, b],
            outputs=[Arcs.output("from_a", "C", passes_on="a"), Arcs.output("from_b", "C", passes_on="b")],
        ),
    ], params=params, record_events=True)


def tokens(net: Net) -> dict[str, list[Any]]:
    return {place.name: list(place.tokens) for place in net.places}


def status(net: Net, name: str = "Merge"):
    return TransitionStatuses.of_net(net)[name]


@pytest.mark.asyncio
class TestWorkedExampleOne:
    async def test_declaration_order_a_takes_three_leaving_b_its_least_then_b_takes_two(self):
        net = merging(BindingFunctions.declaration_order())
        await NetOperations.fire(net)
        assert tokens(net) == {"A": [], "B": ["b3", "b4"], "C": ["a1", "a2", "a3", "b1", "b2"]}
        assert not status(net).enabling.enabled, "next, a finds none"

    async def test_even_shares_one_each_then_the_three_left_dealt_a_b_a(self):
        net = merging(BindingFunctions.even_shares())
        await NetOperations.fire(net)
        assert tokens(net) == {"A": [], "B": ["b3", "b4"], "C": ["a1", "a2", "a3", "b1", "b2"]}

    async def test_as_much_as_fits_decides_a_alone_and_b_takes_what_is_left_by_the_default(self):
        net = merging(BindingFunctions.as_much_as_fits("a"))
        await NetOperations.fire(net)
        assert tokens(net) == {"A": [], "B": ["b3", "b4"], "C": ["a1", "a2", "a3", "b1", "b2"]}
        [launched] = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert [told.arc for told in launched.left_behind] == ["b"], "the default tells what it left; a tells nothing"

    @pytest.mark.parametrize("binding, b_first, a_took, b_took", [
        (BindingFunctions.declaration_order(), False, 3, 1), (BindingFunctions.even_shares(), False, 2, 2),
        (BindingFunctions.as_much_as_fits("a"), False, 3, 1), (BindingFunctions.declaration_order(), True, 1, 3),
    ], ids=["declaration order", "even shares", "as much as fits", "b declared first"])
    async def test_with_c_holding_one_token_they_part(self, binding, b_first, a_took, b_took):
        net = merging(binding, ("c0",), b_first=b_first)
        await NetOperations.fire(net)
        assert tokens(net)["C"] == ["c0", *["a1", "a2", "a3"][:a_took], *["b1", "b2", "b3", "b4"][:b_took]]

    async def test_the_arcs_named_are_decided_and_the_others_left_to_the_default(self):
        net = merging(BindingFunctions.declaration_order("b"))
        assert BindingFunctions.arcs_of(net.transitions[0]) == ("b",)
        await NetOperations.fire(net)
        assert tokens(net) == {"A": ["a2", "a3"], "B": [], "C": ["a1", "b1", "b2", "b3", "b4"]}, (
            "b takes as much as fits, leaving a, left to the default, its least"
        )


@pytest.mark.asyncio
class TestAsMuchAsFits:
    async def test_up_to_its_most(self):
        net = merging(BindingFunctions.as_much_as_fits("a", most=2))
        await NetOperations.fire(net)
        assert tokens(net)["C"] == ["a1", "a2", "b1", "b2", "b3"]

    async def test_up_to_a_parameter_and_asked_again_once_it_is_set(self):
        net = merging(BindingFunctions.as_much_as_fits("a", most=Parameter("most")), params={"most": 1})
        assert KeptAnswers.index(net).by_param["most"] == ("Merge",)
        NetParams.set(net, "most", 2)
        await NetOperations.fire(net)
        assert tokens(net)["C"] == ["a1", "a2", "b1", "b2", "b3"]

    async def test_nothing_moves_below_its_least(self):
        net = merging(BindingFunctions.as_much_as_fits("a", least=Parameter("least")), ("c0", "c1"),
                      params={"least": 3})
        told = status(net)
        assert (told.enabling.enabled, told.held_back) == (False, HeldBack(limit="room", arc="from_a", place="C")), (
            "3 and b's least do not fit in the room of 3"
        )
        NetParams.set(net, "least", 2)
        await NetOperations.fire(net)
        assert tokens(net)["C"] == ["c0", "c1", "a1", "a2", "b1"]

    async def test_it_keeps_a_place_s_minimum(self):
        def count(xs: list[int]) -> int:
            return len(xs)

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4, 5], minimum=2), Place("Out", int),
            Transition("Take", count, inline=True, binding_function=BindingFunctions.as_much_as_fits("xs"),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        await NetOperations.fire(net)
        assert tokens(net) == {"Stock": [4, 5], "Out": [3]}

    async def test_it_takes_free_tokens_and_never_waits_for_one_in_use(self):
        def count(xs: list[int]) -> int:
            return len(xs)

        def look(x: int) -> int:
            return x

        def second(x: int) -> bool:
            return x == 2

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int), Place("Seen", int),
            Transition("Look", look, inline=True, waits_for_launch=True,
                       inputs=[Arcs.read("x", "Stock", filter=Filters.function(second))],
                       outputs=[Arcs.output("seen", "Seen")]),
            Transition("Take", count, inline=True, binding_function=BindingFunctions.as_much_as_fits("xs"),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        await NetOperations.fire(net, "Look")
        told = status(net, "Take")
        assert (told.enabling.enabled, told.enabling.waiting_for_free_token) == (True, False)
        await NetOperations.fire(net, "Take")
        assert tokens(net)["Stock"] == [2] and tokens(net)["Out"] == [2]


@pytest.mark.asyncio
class TestDeclarationOrderAndEvenShares:
    async def test_two_reset_arcs_it_decides_on_one_place_each_leaving_the_later_its_least(self):
        def split(low: list[int], high: list[int]) -> Results:
            return Results(low=len(low), high=len(high))

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4]), Place("Low", int), Place("High", int),
            Transition("Split", split, inline=True, binding_function=BindingFunctions.declaration_order(),
                       inputs=[Arcs.take("low", "Stock", list_of="all"),
                               Arcs.take("high", "Stock", list_of="all", at_least=1)],
                       outputs=[Arcs.output("low", "Low"), Arcs.output("high", "High")]),
        ])
        await NetOperations.fire(net)
        assert tokens(net) == {"Stock": [], "Low": [3], "High": [1]}

    async def test_even_shares_deals_one_token_at_a_time_on_one_place(self):
        def split(low: list[int], high: list[int]) -> Results:
            return Results(low=low, high=high)

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4, 5]), Place("Low", int), Place("High", int),
            Transition("Split", split, inline=True, binding_function=BindingFunctions.even_shares(),
                       inputs=[Arcs.take("low", "Stock", list_of="all"), Arcs.take("high", "Stock", list_of="all")],
                       outputs=[Arcs.output("low", "Low", at_most=Arcs.as_many_as("low")),
                                Arcs.output("high", "High", at_most=Arcs.as_many_as("high"))]),
        ])
        await NetOperations.fire(net)
        assert tokens(net) == {"Stock": [], "Low": [1, 3, 5], "High": [2, 4]}

    async def test_where_even_the_leasts_do_not_fit_the_room_holds_it_back(self):
        net = merging(BindingFunctions.even_shares(), ("c0", "c1", "c2", "c3"))
        told = status(net)
        assert (told.enabling.enabled, told.held_back) == (False, HeldBack(limit="room", arc="from_a", place="C"))
        with pytest.raises(NotEnabledError) as refused:
            await NetOperations.fire(net, "Merge")
        assert refused.value.why == "no room in place 'C': it has room for 1 and the firing needs 2"


class TestMakingOne:
    def test_each_goes_by_its_name_and_none_is_a_designer_s(self):
        made = [BindingFunctions.as_much_as_fits("a"), BindingFunctions.declaration_order("a", "b"),
                BindingFunctions.even_shares()]
        assert [each.function for each in made] == ["as_much_as_fits", "declaration_order", "even_shares"]
        assert all(each.call is None for each in made)

    def test_two_made_alike_are_equal_and_others_not(self):
        assert BindingFunctions.declaration_order("a", "b") == BindingFunctions.declaration_order("a", "b")
        assert BindingFunctions.declaration_order("a", "b") != BindingFunctions.declaration_order("b", "a")
        assert BindingFunctions.declaration_order() != BindingFunctions.even_shares()
        assert BindingFunctions.as_much_as_fits("a", most=2) == BindingFunctions.as_much_as_fits("a", most=2)
        assert BindingFunctions.as_much_as_fits("a", most=2) != BindingFunctions.as_much_as_fits("a", most=3)
        assert hash(BindingFunctions.even_shares("a")) == hash(BindingFunctions.even_shares("a"))

    def test_a_bound_is_read_back(self):
        made = BindingFunctions.as_much_as_fits("a", least=1, most=Parameter("most"))
        assert BindingFunctions._standard_of(made) == (("a",), 1, Parameter("most"))

    @pytest.mark.parametrize("make, error, words", [
        (lambda: BindingFunctions.as_much_as_fits(""), ValueError,
         "BindingFunctions.as_much_as_fits takes the name of the arc of all it decides, a string of one character or "
         "more, not ''"),
        (lambda: BindingFunctions.as_much_as_fits(3), TypeError,  # type: ignore[arg-type]
         "BindingFunctions.as_much_as_fits takes the name of the arc of all it decides, a string of one character or "
         "more, not 3"),
        (lambda: BindingFunctions.as_much_as_fits("a", least=-1), ValueError,
         "the least of BindingFunctions.as_much_as_fits is a whole number, 0 or more, or a Parameter, not -1"),
        (lambda: BindingFunctions.as_much_as_fits("a", least=True), TypeError,
         "the least of BindingFunctions.as_much_as_fits is a whole number, 0 or more, or a Parameter, not True"),
        (lambda: BindingFunctions.as_much_as_fits("a", most=0), ValueError,
         "the most of BindingFunctions.as_much_as_fits is a whole number, 1 or more, or a Parameter, not 0"),
        (lambda: BindingFunctions.as_much_as_fits("a", most=1.5), TypeError,  # type: ignore[arg-type]
         "the most of BindingFunctions.as_much_as_fits is a whole number, 1 or more, or a Parameter, not 1.5"),
        (lambda: BindingFunctions.as_much_as_fits("a", least=3, most=2), ValueError,
         "BindingFunctions.as_much_as_fits('a') has a least of 3 above its most of 2, so nothing could ever move"),
        (lambda: BindingFunctions.declaration_order("a", ""), ValueError,
         "BindingFunctions.declaration_order takes the names of the arcs of all it decides, each a string of one "
         "character or more, not ''"),
        (lambda: BindingFunctions.even_shares("a", "a"), ValueError,
         "BindingFunctions.even_shares names the arc 'a' twice; it names each arc it decides once"),
    ])
    def test_what_is_refused_as_it_is_made(self, make, error, words):
        with pytest.raises(error, match=re.escape(words)):
            make()

    @pytest.mark.parametrize("name", ["as_much_as_fits", "declaration_order", "even_shares", "mine"])
    def test_none_is_made_without_its_function_but_by_binding_functions(self, name):
        with pytest.raises(ValueError, match=re.escape(
            f"the binding function {name!r} has no function to call: a designer's is made by "
            f"BindingFunctions.function(f), and a standard one by BindingFunctions.as_much_as_fits, "
            f".declaration_order or .even_shares"
        )):
            BindingFunction(function=name)


def build(binding: BindingFunction, inputs: Optional[list] = None, params: Optional[dict] = None) -> Net:
    def work(a: list[int], b: int = 0, c: list[int] = []) -> int:  # noqa: B006
        return len(a)

    return NetOperations.build([
        Place("A", int, [1, 2]), Place("B", int, [3]), Place("C", int, [4]), Place("Out", int, capacity=5),
        Transition("T", work, inline=True, binding_function=binding,
                   inputs=inputs if inputs is not None else [Arcs.take("a", "A", list_of="all"), Arcs.take("b", "B")],
                   outputs=[Arcs.output("out", "Out")]),
    ], params=params)


class TestRefusedWhenBuilt:
    @pytest.mark.parametrize("binding, words", [
        (BindingFunctions.as_much_as_fits("z"), "the binding function 'as_much_as_fits' of transition 'T' names 'z', "
                                                "which is no input arc of the transition"),
        (BindingFunctions.declaration_order("a", "b"), "the binding function 'declaration_order' of transition 'T' names "
                                                       "input arc 'b', which does not take all; a standard binding "
                                                       "function decides only input arcs that take all"),
        (BindingFunctions.even_shares("a", "c"), "the binding function 'even_shares' of transition 'T' names survey "
                                                 "arc 'c', which does not take all"),
    ])
    def test_an_arc_that_is_no_arc_of_all_that_takes(self, binding, words):
        with pytest.raises(ValueError, match=re.escape(words)):
            build(binding, [Arcs.take("a", "A", list_of="all"), Arcs.take("b", "B"), Arcs.read("c", "C", list_of="all")])

    @pytest.mark.parametrize("arc, words", [
        (Arcs.inhibit("full", "Vat", amount=5), "inhibitor arc 'full'"), (Arcs.inhibit("full", "Vat"), "inhibitor arc 'full'"),
        (Arcs.inhibit("full", "B"), "inhibitor arc 'full'"), (Arcs.read("full", "Vat", amount=5), "read arc 'full'"),
        (Arcs.read("full", "Vat", amount="all"), "survey arc 'full'"),
    ])
    def test_an_arc_that_hands_no_tokens_is_named_for_what_it_is(self, arc, words):
        def work(a: list[int]) -> None:
            return None

        with pytest.raises(ValueError, match=re.escape(
            f"the binding function 'as_much_as_fits' of transition 'T' names {words}, which does not take all; a standard "
            f"binding function decides only input arcs that take all"
        )):
            NetOperations.build([
                Place("A", int), Place("B", int), QuantitativePlace("Vat", "whole"),
                Transition("T", work, binding_function=BindingFunctions.as_much_as_fits("full"),
                           inputs=[Arcs.take("a", "A", list_of="all"), arc]),
            ])

    def test_none_named_where_the_transition_has_no_arc_of_all(self):
        with pytest.raises(ValueError, match=re.escape(
            "the binding function 'even_shares' of transition 'T' names no arc, so it decides every input arc of the "
            "transition that takes all, and it has none"
        )):
            build(BindingFunctions.even_shares(), [Arcs.take("a", "A", list_of=1), Arcs.take("b", "B")])

    @pytest.mark.parametrize("binding, params, words", [
        (BindingFunctions.as_much_as_fits("a", most=Parameter("most")), {}, "the binding function 'as_much_as_fits' of "
         "transition 'T' reads its most from parameter 'most', which is no parameter of the net"),
        (BindingFunctions.as_much_as_fits("a", most=Parameter("most")), {"most": 0}, "the binding function "
         "'as_much_as_fits' of transition 'T' reads its most from parameter 'most', which holds 0; a most is a whole "
         "number, 1 or more"),
        (BindingFunctions.as_much_as_fits("a", least=Parameter("least")), {"least": "two"}, "reads its least from "
         "parameter 'least', which holds \"two\"; a least is a whole number, 0 or more"),
        (BindingFunctions.as_much_as_fits("a", least=Parameter("least"), most=2), {"least": 3}, "the binding function "
         "'as_much_as_fits' of transition 'T' has a least of 3 above its most of 2, so nothing could ever move"),
        (BindingFunctions.as_much_as_fits("a", most=1), {}, "the binding function 'as_much_as_fits' of transition 'T' "
         "has a least of 2 above its most of 1, so nothing could ever move"),
    ])
    def test_a_bound_that_cannot_be(self, binding, params, words):
        with pytest.raises(ValueError, match=re.escape(words)):
            build(binding, [Arcs.take("a", "A", list_of="all", at_least=2 if not params else 0), Arcs.take("b", "B")],
                  params)

    def test_a_filter_over_all_on_an_arc_it_decides(self):
        def first(tokens: list[int]) -> list[int]:
            return tokens[:1]

        with pytest.raises(ValueError, match=re.escape(
            "input arc 'a' of transition 'T' has the filter over all 'first', and the binding function "
            "'as_much_as_fits' of transition 'T' decides it"
        )):
            build(BindingFunctions.as_much_as_fits("a"),
                  [Arcs.take("a", "A", list_of="all", filter=Filters.over_all(first)), Arcs.take("b", "B")])

    def test_two_transitions_may_declare_one_standard_function(self):
        def count(xs: list[int]) -> int:
            return len(xs)

        NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("One", count, binding_function=BindingFunctions.even_shares(),
                       inputs=[Arcs.take("xs", "A", list_of="all")], outputs=[Arcs.output("out", "Out")]),
            Transition("Two", count, binding_function=BindingFunctions.even_shares(),
                       inputs=[Arcs.take("xs", "B", list_of="all")], outputs=[Arcs.output("out", "Out")]),
        ])


@pytest.mark.asyncio
class TestNotWorkedOutWhereNoAnswerCouldBeEnough:
    """Where an arc of all it decides has fewer candidates than its ``at least``, or
    than the least given to ``as_much_as_fits``, it is not worked out, as a designer's
    is not asked: that choice has no binding."""

    @pytest.mark.parametrize("binding, least", [
        (BindingFunctions.as_much_as_fits("a"), 4),
        (BindingFunctions.as_much_as_fits("a", least=4), 1),
        (BindingFunctions.as_much_as_fits("a", least=Parameter("least")), 1),
        (BindingFunctions.declaration_order(), 4),
        (BindingFunctions.even_shares(), 4),
    ], ids=["as much as fits", "as much as fits, at least 4", "as much as fits, at least <least>",
            "declaration order", "even shares"])
    async def test_a_has_three_candidates(self, binding, least, monkeypatch):
        worked: list[str] = []
        standard = Bindings._standard

        def counted(transition: Transition, *rest: Any) -> Any:
            worked.append(transition.name)
            return standard(transition, *rest)

        monkeypatch.setattr(Bindings, "_standard", staticmethod(counted))
        net = merging(binding, params={"least": 4}, a_least=least)
        told = status(net)
        assert (told.enabling.enabled, told.binding_failed, told.held_back) == (False, False, None)
        assert worked == []

    @pytest.mark.parametrize("least, a_least", [(None, 4), (4, 1)], ids=["short of the arc's at least", "short of its least"])
    async def test_a_most_that_cannot_be_is_no_failure_while_it_is_not_worked_out(self, least, a_least):
        net = merging(BindingFunctions.as_much_as_fits("a", least=least, most=Parameter("most")), params={"most": 5},
                      a_least=a_least)
        NetParams.set(net, "most", 0)
        told = status(net)
        assert (told.enabling.enabled, told.binding_failed) == (False, False)
        assert await NetOperations.fire(net) is None
        enough = merging(BindingFunctions.as_much_as_fits("a", least=least and 3, most=Parameter("most")),
                         params={"most": 5}, a_least=min(a_least, 3))
        NetParams.set(enough, "most", 0)
        assert status(enough).binding_failed, "with candidates enough it is worked out, and its most fails"


@pytest.mark.asyncio
class TestAFailure:
    async def test_a_parameter_set_to_what_no_bound_can_be_is_a_failure(self):
        net = merging(BindingFunctions.as_much_as_fits("a", most=Parameter("most")), params={"most": 1})
        NetParams.set(net, "most", 0)
        told = status(net)
        assert (told.binding_failed, told.enabling.enabled) == (True, False)
        with pytest.raises(ValueError, match=re.escape(
            "the binding function 'as_much_as_fits' of transition 'Merge' reads its most from parameter 'most', which "
            "holds 0; a most is a whole number, 1 or more"
        )):
            await NetOperations.fire(net)
        assert tokens(net)["C"] == [], "nothing taken"
