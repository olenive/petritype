"""A place's limits: its capacity, the most tokens it may hold, and its minimum, how
many a token leaving it must leave behind (``PlaceLimits``).

What a place holds is counted over the firings reserved or in flight: the tokens
present, those out with a firing and the room a firing reserved for tokens coming
beyond its own tokens out of the place. A limit no firing could ever meet is refused
when the net is built. A transition is enabled only if its firing fits, an arc that
takes all takes what the limits leave it, a write from outside a firing that would
break a limit is refused whole, and the drawing writes the limits under the place's
name."""

import asyncio
import copy
import pickle
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BelowMinimumError, Extend, Filters, FiringInFlight, Holding, LeftBehind, Launched, Net, NetJson,
    NetOperations, NestedNets, NotEnabledError, PassOn, Place, PlaceFullError, PlaceLimits, Port, Reserved, Results,
    RunContext, Runner, SetTokens, SubnetPlace, TokensBeingReadError, Transition, TransitionFailedError,
    TransitionStatuses,
)
from petritype.core.net_components import KeptAnswers

from firing_helpers import landed, refusals_told


def same(x: int) -> int:
    return x


def pack(xs: list[int]) -> int:
    return len(xs)


def every(xs: list[int]) -> list[int]:
    return xs


def first(xs: list[int]) -> int:
    return xs[0]


def keep(xs: list[int]) -> list[PassOn]:
    return [PassOn(x) for x in xs]


def big(x: int) -> bool:
    return x >= 10


def build(*nodes: Any, **settings: Any) -> Net:
    """A net of ``nodes``, exposed unless ``settings`` say, so the tests write any place."""
    return NetOperations.build(list(nodes), **{"exposed": True, **settings})


def enabled(net: Net, name: str) -> bool:
    return TransitionStatuses.of(net, name).enabling.enabled


def degree(net: Net, name: str) -> int:
    return TransitionStatuses.of(net, name).enabling.enabling_degree


def refusal(net: Net, name: str) -> str:
    """Why firing ``name`` by name is refused, its ``NotEnabledError``'s ``why``."""
    async def go() -> None:
        await NetOperations.fire(net, name)

    with pytest.raises(NotEnabledError) as refused:
        asyncio.run(go())
    assert refused.value.why is not None
    return refused.value.why


def fire(net: Net, name: Optional[str] = None) -> None:
    async def go() -> None:
        firing = await NetOperations.fire(net, name, wait=True)
        assert firing is not None
        landed(firing)

    asyncio.run(go())


def holding(net: Net, place: Any) -> tuple[int, int, int, int, Optional[int]]:
    held = PlaceLimits.holding(net, place)
    return held.present, held.out, held.coming, held.held, held.room


def apply(net: Net, command: Any) -> None:
    """Apply ``command`` through a strict run context, as the protocol runner does."""
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(command)
    Runner.drain_inbox(ctx)


# --- declaring ---------------------------------------------------------------------------


class TestDeclaring:

    def test_a_place_declares_a_capacity_and_a_minimum_by_keyword(self):
        place = Place("Shelf", int, [1, 2], capacity=5, minimum=1)
        assert (place.capacity, place.minimum) == (5, 1)
        plain = Place("Bin", int)
        assert (plain.capacity, plain.minimum) == (None, 0), "no capacity and a minimum of 0 unless declared"

    @pytest.mark.parametrize("settings, said", [
        ({"capacity": 0}, "has capacity 0; a capacity is the most tokens a place may hold, 1 or more"),
        ({"capacity": -2}, "has capacity -2"),
        ({"minimum": -1}, "has minimum -1; a minimum is a number of tokens, 0 or more"),
        ({"capacity": 2, "minimum": 3}, "has minimum 3 above its capacity 2"),
    ])
    def test_a_limit_out_of_range_is_refused(self, settings, said):
        with pytest.raises(ValueError, match=said):
            Place("Shelf", int, **settings)

    @pytest.mark.parametrize("settings", [{"capacity": True}, {"minimum": False}, {"capacity": 2.0}, {"minimum": "1"}])
    def test_a_limit_is_a_whole_number(self, settings):
        with pytest.raises(ValueError):
            Place("Shelf", int, **settings)

    def test_tokens_as_built_over_the_capacity_are_refused(self):
        with pytest.raises(ValueError, match="is built with 3 tokens, over its capacity 2"):
            Place("Shelf", int, [1, 2, 3], capacity=2)

    def test_tokens_as_built_below_the_minimum_are_allowed(self):
        assert Place("Shelf", int, [1], minimum=3).tokens == [1]

    def test_the_limits_are_fixed_once_built(self):
        place = Place("Shelf", int, capacity=2, minimum=1)
        for name in ("capacity", "minimum"):
            with pytest.raises(AttributeError, match=f"so '{name}' cannot be set on it"):
                setattr(place, name, 3)

    def test_a_copy_with_a_change_is_checked_again(self):
        place = Place("Shelf", int, [1, 2], capacity=2)
        with pytest.raises(ValueError, match="over its capacity 1"):
            place.model_copy(update={"capacity": 1})

    def test_a_limit_is_no_positional_argument(self):
        with pytest.raises(TypeError):
            Place("Shelf", int, [], False, None, None, False, None, 3)  # type: ignore[misc]

    def test_a_subnet_place_declares_no_limit(self):
        inner = build(Place("Bay", int, port=True))
        for limit in ("capacity", "minimum"):
            with pytest.raises(ValueError, match=f"subnet place 'Garage' declares {limit}; a subnet place holds its one net"):
                SubnetPlace(name="Garage", subnet=inner, **{limit: 1})

    def test_an_output_arc_of_any_number_into_a_place_with_a_capacity_is_refused(self):
        with pytest.raises(ValueError, match="may carry any number of tokens, 0..any, but its place has a capacity of 3"):
            build(
                Place("In", int, [1]), Place("Out", int, capacity=3),
                Transition("Spread", lambda x: [x], inputs=[Arcs.take("x", "In")],
                           outputs=[Arcs.output("out", "Out", at_least=0, at_most="any")]),
            )

    def test_an_output_arc_of_any_number_into_a_port_with_a_capacity_is_refused(self):
        garage = build(Place("Bay", int, port=True, capacity=2), template="Garage")
        with pytest.raises(ValueError, match="to port 'Bay' of 'Garage' may carry any number"):
            build(
                Place("In", int, [1]), SubnetPlace("Garage", garage),
                Transition("Spread", lambda x: [x], inputs=[Arcs.take("x", "In")],
                           outputs=[Arcs.output("out", Port("Garage", "Bay"), at_least=0, at_most="any")]),
            )

    def test_an_output_arc_with_a_most_into_a_place_with_a_capacity_is_built(self):
        net = build(
            Place("In", int, [1]), Place("Out", int, capacity=3),
            Transition("Spread", every, inputs=[Arcs.take("xs", "In", list_of="all")],
                       outputs=[Arcs.output("out", "Out", at_most=Arcs.as_many_as("xs"))]),
        )
        assert net.place("Out").capacity == 3

    @pytest.mark.parametrize("declared, said", [
        ({"count": 4}, "carries 4 tokens"),
        ({"at_least": 0, "at_most": 4}, "may carry 4 tokens, 0..4"),
    ])
    def test_an_output_arc_whose_fixed_most_is_above_the_capacity_is_refused(self, declared, said):
        with pytest.raises(ValueError) as refused:
            build(
                Place("In", int, [1]), Place("Out", int, capacity=3),
                Transition("Spread", lambda x: [x], inputs=[Arcs.take("x", "In")],
                           outputs=[Arcs.output("out", "Out", **declared)]),
            )
        assert (
            f"output arc 'out' of transition 'Spread' to 'Out' {said}, but its place has a capacity of 3, and a "
            f"firing reserves room for the most its arc may carry as it takes its tokens, so transition 'Spread' "
            f"could never be enabled. Declare no more than 3 along the arc, or a larger capacity"
        ) in str(refused.value)

    def test_an_output_arc_into_a_port_whose_fixed_most_is_above_the_capacity_is_refused(self):
        garage = build(Place("Bay", int, port=True, capacity=2), template="Garage")
        with pytest.raises(ValueError, match="to port 'Bay' of 'Garage' carries 3 tokens, but its place has a capacity of 2"):
            build(
                Place("In", int, [1]), SubnetPlace("Garage", garage),
                Transition("Spread", lambda x: [x], inputs=[Arcs.take("x", "In")],
                           outputs=[Arcs.output("out", Port("Garage", "Bay"), count=3)]),
            )

    def test_an_output_arc_whose_fixed_most_is_the_capacity_is_built(self):
        def spread(xs: list[int]) -> Results:
            return Results(out=xs, side=xs)

        net = build(
            Place("In", int, [1, 2, 3, 4]), Place("Out", int, capacity=3), Place("Side", int, capacity=1),
            Transition("Spread", spread, inputs=[Arcs.take("xs", "In", list_of="all")],
                       outputs=[Arcs.output("out", "Out", at_least=0, at_most=3),
                                Arcs.output("side", "Side", count=Arcs.as_many_as("xs"))]),
        )
        assert enabled(net, "Spread"), "room for 3 in Out, and the take of all cut to the room for 1 in Side"

    @pytest.mark.parametrize("tokens, settings, said", [
        (3, {"capacity": 2}, "takes 3 tokens, but its place has a capacity of 2: a firing needs 3 present, more than "
                             "the place may hold, so transition 'Sell' could never be enabled. Take fewer, or declare "
                             "a larger capacity"),
        (2, {"capacity": 3, "minimum": 2}, "takes 2 tokens, but its place has a capacity of 3 and keeps 2: a firing "
                                           "needs 4 present, to leave 2 behind, more than the place may hold, so "
                                           "transition 'Sell' could never be enabled. Take fewer, or declare a "
                                           "larger capacity or a smaller minimum"),
        (1, {"capacity": 2, "minimum": 2}, "takes 1 token, but its place has a capacity of 2 and keeps 2: a firing "
                                           "needs 3 present"),
    ])
    def test_an_arc_that_takes_more_than_a_place_could_give_is_refused(self, tokens, settings, said):
        function = first if tokens > 1 else (lambda xs: xs)
        with pytest.raises(ValueError) as refused:
            build(
                Place("Stock", int, **settings), Place("Sold", int),
                Transition("Sell", function, inputs=[Arcs.take("xs", "Stock", list_of=None if tokens == 1 else tokens)],
                           outputs=[Arcs.output("box", "Sold")]),
            )
        assert f"input arc 'xs' from place 'Stock' to transition 'Sell' {said}" in str(refused.value)

    def test_a_list_of_one_takes_1_token_against_the_limits(self):
        def function(xs: list[int]) -> int:
            return 1

        with pytest.raises(ValueError) as refused:
            build(
                Place("Stock", int, capacity=2, minimum=2), Place("Sold", int),
                Transition("Sell", function, inputs=[Arcs.take("xs", "Stock", list_of=1)],
                           outputs=[Arcs.output("box", "Sold")]),
            )
        assert (
            "input arc 'xs' from place 'Stock' to transition 'Sell' takes 1 token, but its place has a capacity of 2 "
            "and keeps 2: a firing needs 3 present"
        ) in str(refused.value)

    def test_an_arc_that_takes_more_than_a_port_could_give_is_refused(self):
        garage = build(Place("Bay", int, port=True, capacity=2, minimum=1), template="Garage")
        with pytest.raises(ValueError, match="input arc 'xs' from port 'Bay' of subnet place 'Garage' to transition "
                                             "'Empty' takes 2 tokens, but its place has a capacity of 2 and keeps 1"):
            build(
                SubnetPlace("Garage", garage), Place("Out", int),
                Transition("Empty", pack, inputs=[Arcs.take("xs", Port("Garage", "Bay"), list_of=2)],
                           outputs=[Arcs.output("box", "Out")]),
            )

    def test_an_arc_that_takes_what_a_place_could_give_is_built(self):
        net = build(
            Place("Stock", int, [1, 2, 3], capacity=3, minimum=1), Place("Sold", int),
            Transition("Sell", pack, inline=True, inputs=[Arcs.take("xs", "Stock", list_of=2)],
                       outputs=[Arcs.output("box", "Sold")]),
        )
        assert enabled(net, "Sell"), "2 taken and 1 kept: the capacity of 3"

    @pytest.mark.parametrize("arc, function, settings, said", [
        (Arcs.read("xs", "Stock", list_of=3), first, {"capacity": 2},
         "read arc 'xs' from place 'Stock' to transition 'Sell' reads 3 tokens, but its place has a capacity of 2: a "
         "firing needs 3 present, more than the place may hold, so transition 'Sell' could never be enabled. Read "
         "fewer, or declare a larger capacity"),
        (Arcs.read("xs", "Stock", list_of="all", at_least=3), first, {"capacity": 2},
         "survey arc 'xs' from place 'Stock' to transition 'Sell' reads all with at_least=3, but its place has a "
         "capacity of 2: a firing needs 3 present, more than the place may hold, so transition 'Sell' could never be "
         "enabled. Declare a smaller least, or declare a larger capacity"),
        (Arcs.take("xs", "Stock", list_of="all", at_least=3), first, {"capacity": 2},
         "reset arc 'xs' from place 'Stock' to transition 'Sell' takes all with at_least=3, but its place has a "
         "capacity of 2: a firing needs 3 present, more than the place may hold, so transition 'Sell' could never be "
         "enabled. Declare a smaller least, or declare a larger capacity"),
        (Arcs.take("xs", "Stock", list_of="all", at_least=2), first, {"capacity": 3, "minimum": 2},
         "reset arc 'xs' from place 'Stock' to transition 'Sell' takes all with at_least=2, but its place has a "
         "capacity of 3 and keeps 2: a firing needs 4 present, to leave 2 behind, more than the place may hold, so "
         "transition 'Sell' could never be enabled. Declare a smaller least, or declare a larger capacity or a "
         "smaller minimum"),
    ])
    def test_an_arc_that_reads_or_takes_all_more_than_a_place_could_hold_is_refused(self, arc, function, settings, said):
        with pytest.raises(ValueError) as refused:
            build(
                Place("Stock", int, **settings), Place("Sold", int),
                Transition("Sell", function, inputs=[arc], outputs=[Arcs.output("box", "Sold")]),
            )
        assert said in str(refused.value)

    def test_a_read_needs_no_room_for_the_minimum(self):
        net = build(
            Place("Stock", int, [1, 2, 3], capacity=3, minimum=3), Place("Sold", int),
            Transition("Look", pack, inline=True, inputs=[Arcs.read("xs", "Stock", list_of=3)],
                       outputs=[Arcs.output("box", "Sold")]),
            Transition("Count", pack, inline=True, inputs=[Arcs.read("xs", "Stock", list_of="all", at_least=3)],
                       outputs=[Arcs.output("box", "Sold")]),
        )
        assert enabled(net, "Look") and enabled(net, "Count"), "reading leaves the 3 it keeps"

    def test_a_take_of_all_with_a_least_that_fits_is_built(self):
        net = build(
            Place("Stock", int, [1, 2, 3], capacity=3, minimum=1), Place("Sold", int),
            Transition("Clear", pack, inline=True, inputs=[Arcs.take("xs", "Stock", list_of="all", at_least=2)],
                       outputs=[Arcs.output("box", "Sold")]),
        )
        assert enabled(net, "Clear"), "2 taken and 1 kept: the capacity of 3"

    @pytest.mark.parametrize("counts, settings, said", [
        ((2, 2), {"capacity": 3},
         "input arcs 'a0' and 'a1' from place 'Stock' to transition 'Sell' take 4 tokens together, 2 and 2, but their "
         "place has a capacity of 3: a firing needs 4 present, more than the place may hold, so transition 'Sell' "
         "could never be enabled. Take fewer, or declare a larger capacity"),
        ((1, 1, 1), {"capacity": 3, "minimum": 1},
         "input arcs 'a0', 'a1' and 'a2' from place 'Stock' to transition 'Sell' take 3 tokens together, 1, 1 and 1, "
         "but their place has a capacity of 3 and keeps 1: a firing needs 4 present, to leave 1 behind, more than "
         "the place may hold, so transition 'Sell' could never be enabled. Take fewer, or declare a larger capacity "
         "or a smaller minimum"),
    ])
    def test_arcs_that_take_from_one_place_more_than_it_could_give_together_are_refused(self, counts, settings, said):
        def sell(**given: Any) -> int:
            return 1

        inputs = [Arcs.take(f"a{at}", "Stock", list_of=None if count == 1 else count) for at, count in enumerate(counts)]
        sell.__annotations__ = {
            arc.name: (int if arc.list_of is None else list[int]) for arc in inputs
        } | {"return": int}
        with pytest.raises(ValueError) as refused:
            build(
                Place("Stock", int, **settings), Place("Sold", int),
                Transition("Sell", sell, inputs=inputs, outputs=[Arcs.output("box", "Sold")]),
            )
        assert said in str(refused.value)

    def test_arcs_that_take_from_a_port_more_than_it_could_give_together_are_refused(self):
        def two(a: int, b: list[int]) -> int:
            return a

        garage = build(Place("Bay", int, port=True, capacity=2), template="Garage")
        with pytest.raises(ValueError, match="input arcs 'a' and 'b' from port 'Bay' of subnet place 'Garage' to "
                                             "transition 'Empty' take 3 tokens together, 1 and 2, but their place has "
                                             "a capacity of 2"):
            build(
                SubnetPlace("Garage", garage), Place("Out", int),
                Transition("Empty", two, inputs=[Arcs.take("a", Port("Garage", "Bay")),
                                                             Arcs.take("b", Port("Garage", "Bay"), list_of=2)],
                           outputs=[Arcs.output("box", "Out")]),
            )

    def test_arcs_that_take_together_what_a_place_could_give_are_built(self):
        net = build(
            Place("Stock", int, [1, 2, 3], capacity=3, minimum=1), Place("Sold", int),
            Transition("Sell", lambda a, b: a, inline=True, inputs=[Arcs.take("a", "Stock"), Arcs.take("b", "Stock")],
                       outputs=[Arcs.output("box", "Sold")]),
        )
        assert enabled(net, "Sell"), "1 and 1 taken and 1 kept: the capacity of 3"

    @pytest.mark.parametrize("declared, said", [
        ({"count": Arcs.as_many_as("xs")}, "carries as many tokens as input arc 'xs' takes, 3"),
        ({"passes_on": "xs"}, "carries as many tokens as input arc 'xs' takes, 3"),
        ({"at_least": 0, "at_most": Arcs.as_many_as("xs")},
         "may carry as many tokens as input arc 'xs' takes, 3, 0..as many as xs"),
    ])
    def test_an_output_arc_of_as_many_as_a_fixed_take_above_the_capacity_is_refused(self, declared, said):
        def spread(xs: list[int]) -> Results:
            return Results(out=xs)

        with pytest.raises(ValueError) as refused:
            build(
                Place("In", int), Place("Out", int, capacity=2),
                Transition("Spread", spread, inputs=[Arcs.take("xs", "In", list_of=3)],
                           outputs=[Arcs.output("out", "Out", **declared)]),
            )
        assert (
            f"output arc 'out' of transition 'Spread' to 'Out' {said}, but its place has a capacity of 2, and a firing "
            f"reserves room for the most its arc may carry as it takes its tokens, so transition 'Spread' could never "
            f"be enabled. Declare no more than 2 along the arc, take fewer along 'xs', or declare a larger capacity"
        ) in str(refused.value)

    @pytest.mark.parametrize("declared, said", [
        ({"count": Arcs.as_many_as("xs")}, "carries as many tokens as input arc 'xs' takes"),
        ({"passes_on": "xs"}, "carries as many tokens as input arc 'xs' takes"),
        ({"passes_on": "xs", "count": Arcs.as_many_as("xs")}, "carries as many tokens as input arc 'xs' takes"),
        ({"at_most": Arcs.as_many_as("xs")}, "may carry as many tokens as input arc 'xs' takes, 0..as many as xs"),
        ({"at_least": 1, "at_most": Arcs.as_many_as("xs")},
         "may carry as many tokens as input arc 'xs' takes, 1..as many as xs"),
        ({"passes_on": "xs", "at_least": 1}, "may carry as many tokens as input arc 'xs' takes, 1..as many as xs"),
        ({"passes_on": "xs", "at_most": Arcs.as_many_as("xs")},
         "may carry as many tokens as input arc 'xs' takes, 0..as many as xs"),
    ])
    def test_an_output_arc_that_follows_a_take_of_all_whose_least_is_above_the_capacity_is_refused(
        self, declared, said,
    ):
        def spread(xs: list[int]) -> Results:
            return Results(out=xs)

        with pytest.raises(ValueError) as refused:
            build(
                Place("In", int, [1, 2, 3]), Place("Out", int, capacity=2),
                Transition("Spread", spread, inputs=[Arcs.take("xs", "In", list_of="all", at_least=3)],
                           outputs=[Arcs.output("out", "Out", **declared)]),
            )
        assert (
            f"output arc 'out' of transition 'Spread' to 'Out' {said}, but its place has a capacity of 2, input arc "
            f"'xs' takes all with at_least=3, and a firing reserves room for the most its arc may carry as it takes "
            f"its tokens, so transition 'Spread' could never be enabled. Declare a smaller least along 'xs', or "
            f"declare a larger capacity"
        ) in str(refused.value)

    def test_an_output_arc_into_a_port_that_follows_a_take_of_all_whose_least_is_above_the_capacity_is_refused(self):
        garage = build(Place("Bay", int, port=True, capacity=2), template="Garage")
        with pytest.raises(ValueError, match="to port 'Bay' of 'Garage' carries as many tokens as input arc 'xs' "
                                             "takes, but its place has a capacity of 2, input arc 'xs' takes all with "
                                             "at_least=3"):
            build(
                Place("In", int), SubnetPlace("Garage", garage),
                Transition("Spread", keep, inputs=[Arcs.take("xs", "In", list_of="all", at_least=3)],
                           outputs=[Arcs.output("xs", Port("Garage", "Bay"), passes_on="xs")]),
            )

    def test_an_output_arc_that_follows_a_take_of_all_whose_least_fits_is_built(self):
        net = build(
            Place("In", int, [1, 2, 3]), Place("Out", int, capacity=2),
            Transition("Spread", keep, inline=True, inputs=[Arcs.take("xs", "In", list_of="all", at_least=2)],
                       outputs=[Arcs.output("xs", "Out", passes_on="xs")]),
        )
        assert enabled(net, "Spread"), "the take of all cut to the room for 2 in Out, its least"
        fire(net, "Spread")
        assert net.place("Out").tokens == [1, 2] and net.place("In").tokens == [3]

    def test_an_output_arc_of_a_fixed_most_that_passes_on_a_take_of_all_is_not_judged_by_its_least(self):
        def spread(xs: list[int]) -> Results:
            return Results(out=[PassOn(x) for x in xs[:2]])

        net = build(
            Place("In", int, [1, 2, 3]), Place("Out", int, capacity=2),
            Transition("Spread", spread, inline=True, inputs=[Arcs.take("xs", "In", list_of="all", at_least=3)],
                       outputs=[Arcs.output("out", "Out", passes_on="xs", at_most=2)]),
        )
        assert enabled(net, "Spread"), "its number follows no arc: the take of all is not cut to the room"

    def test_an_inhibitor_arc_and_a_minimum_with_no_capacity_are_not_judged(self):
        net = build(
            Place("Stock", int, [1], capacity=2), Place("Shelf", int, [1, 2], minimum=5), Place("Sold", int),
            Transition("Sell", pack, inline=True,
                       inputs=[Arcs.take("xs", "Shelf", list_of=3), Arcs.inhibit("full", "Stock", count=3)],
                       outputs=[Arcs.output("box", "Sold")]),
        )
        assert not enabled(net, "Sell"), "built, and waiting: 3 to take and 5 to keep, with 2 on the shelf"
        NestedNets.put(net, "Shelf", [3, 4, 5, 6, 7, 8])
        assert enabled(net, "Sell"), "8 on the shelf, and an inhibitor count above the capacity never holds it back"


# --- what a place holds ------------------------------------------------------------------


def gated(gate_box: list) -> Any:
    """An async transition function that waits for the event in ``gate_box`` and returns its token."""
    async def slow(x: int) -> int:
        await gate_box[0].wait()
        return x
    return slow


class TestWhatAPlaceHolds:

    def test_a_place_with_no_firing_holds_its_tokens(self):
        net = build(Place("Shelf", int, [1, 2], capacity=5), Place("Bin", int, [7]))
        assert PlaceLimits.holding(net, "Shelf") == Holding(present=2, out=0, coming=0, held=2, room=3)
        assert PlaceLimits.holding(net, "Bin") == Holding(present=1, out=0, coming=0, held=1, room=None)

    def test_two_transitions_fill_one_place_in_turn_the_second_waiting_while_the_first_is_in_flight(self):
        gate: list = []

        async def go() -> None:
            gate.append(asyncio.Event())
            net = build(
                Place("A", int, [1]), Place("B", int, [2]), Place("Out", int, capacity=1),
                Transition("First", gated(gate), inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("x", "Out")]),
                Transition("Second", same, inline=True, inputs=[Arcs.take("x", "B")],
                           outputs=[Arcs.output("x", "Out")]),
            )
            assert enabled(net, "First") and enabled(net, "Second")
            first = await NetOperations.fire(net, "First")
            assert holding(net, "Out") == (0, 0, 1, 1, 0), "the room is reserved as the tokens are taken"
            assert not enabled(net, "Second")
            with pytest.raises(NotEnabledError) as refused:
                await NetOperations.fire(net, "Second")
            assert refused.value.why == "no room in place 'Out': it has room for 0 and the firing needs 1"
            gate[0].set()
            await NetOperations.wait(net, [first])
            assert net.place("Out").tokens == [1]
            assert holding(net, "Out") == (1, 0, 0, 1, 0)
            assert not enabled(net, "Second"), "full now"
            NestedNets.take(net, "Out")
            assert enabled(net, "Second")
            landed(await NetOperations.fire(net, "Second", wait=True))
            assert net.place("Out").tokens == [2]

        asyncio.run(go())

    def test_a_place_refuses_a_token_while_it_looks_empty(self):
        gate: list = []

        async def go() -> None:
            gate.append(asyncio.Event())

            async def ship(xs: list[int]) -> list[int]:
                await gate[0].wait()
                return xs

            net = build(
                Place("Dock", int, [1, 2], capacity=2), Place("Sea", int),
                Transition("Ship", ship, inputs=[Arcs.take("xs", "Dock", list_of=2)],
                           outputs=[Arcs.output("xs", "Sea", count=2)]),
            )
            ship_firing = await NetOperations.fire(net, "Ship")
            assert net.place("Dock").tokens == []
            assert holding(net, "Dock") == (0, 2, 0, 2, 0), "0 of 2 here, 2 out"
            with pytest.raises(PlaceFullError) as refused:
                NestedNets.put(net, "Dock", [3])
            assert str(refused.value) == (
                "a put into place 'Dock' is refused: place 'Dock' has a capacity of 2 and holds 2, 2 of them held by "
                "firings reserved, in flight or between tries, so it has room for 0 and not for 1"
            )
            assert net.place("Dock").tokens == []
            gate[0].set()
            await NetOperations.wait(net, [ship_firing])
            assert holding(net, "Dock") == (0, 0, 0, 0, 2)
            NestedNets.put(net, "Dock", [3, 4])
            assert net.place("Dock").tokens == [3, 4]

        asyncio.run(go())

    def test_a_failed_firing_s_tokens_fit_back(self):
        gate: list = []

        async def go() -> None:
            gate.append(asyncio.Event())

            async def ship(xs: list[int]) -> list[int]:
                await gate[0].wait()
                raise RuntimeError("the sea is rough")

            net = build(
                Place("Dock", int, [1, 2], capacity=2), Place("Yard", int, [9]), Place("Sea", int),
                Transition("Ship", ship, inputs=[Arcs.take("xs", "Dock", list_of=2)],
                           outputs=[Arcs.output("xs", "Sea", count=2)]),
                Transition("Refill", same, inline=True, inputs=[Arcs.take("x", "Yard")],
                           outputs=[Arcs.output("x", "Dock")]),
            )
            firing = await NetOperations.fire(net, "Ship")
            assert not enabled(net, "Refill"), "the tokens out keep their room"
            gate[0].set()
            [outcome] = await NetOperations.wait(net, [firing])
            assert outcome is not None and not outcome.landed and outcome.kind == "transition_function"
            assert net.place("Dock").tokens == [1, 2]
            assert holding(net, "Dock") == (2, 0, 0, 2, 0)
            assert not enabled(net, "Refill")

        asyncio.run(go())

    def test_a_firing_that_takes_from_and_produces_into_one_place_holds_the_larger(self):
        net = build(
            Place("Count", int, [1], capacity=1),
            Transition("Bump", lambda x: x + 1, inline=True, inputs=[Arcs.take("x", "Count")],
                       outputs=[Arcs.output("x", "Count")]),
        )
        assert enabled(net, "Bump"), "a full place, and the firing gives back the room it takes"
        fire(net, "Bump")
        assert net.place("Count").tokens == [2]

    def test_a_firing_that_takes_one_and_produces_two_into_one_place_needs_one_more(self):
        def split(x: int) -> list[int]:
            return [x, x]

        def a_net(tokens: list[int]) -> Net:
            return build(
                Place("Cells", int, tokens, capacity=3),
                Transition("Split", split, inline=True, inputs=[Arcs.take("x", "Cells")],
                           outputs=[Arcs.output("x", "Cells", count=2)]),
            )

        assert enabled(a_net([1, 2]), "Split")
        full = a_net([1, 2, 3])
        assert not enabled(full, "Split")
        assert refusal(full, "Split") == "no room in place 'Cells': it has room for 0 and the firing needs 1"

    def test_a_firing_that_takes_from_a_place_has_coming_there_only_the_room_beyond_its_tokens_out(self):
        net = build(
            Place("Bin", int, [1, 2, 3], capacity=6),
            Transition("Refill", every, waits_for_launch=True, inputs=[Arcs.take("xs", "Bin", list_of=2)],
                       outputs=[Arcs.output("xs", "Bin", at_least=0, at_most=3)]),
        )
        asyncio.run(NetOperations.fire(net, "Refill"))
        assert PlaceLimits.holding(net, "Bin") == Holding(present=1, out=2, coming=1, held=4, room=2), (
            "2 out and 1 coming: held is present + out + coming"
        )
        [reserved] = NetOperations.firings_reserved(net)
        assert reserved.room_reserved == (("Bin", 1),)

    def test_the_room_reserved_is_told_where_it_is_more_than_none_in_the_order_of_the_output_arcs(self):
        def turn(x: int, y: int) -> Results:
            return Results(left=x, right=[x, y], back=y)

        net = build(
            Place("Left", int, capacity=3), Place("Right", int, [5], capacity=3), Place("Back", int, [7], capacity=2),
            Transition("Turn", turn, waits_for_launch=True, inputs=[Arcs.take("x", "Right"), Arcs.take("y", "Back")],
                       outputs=[Arcs.output("left", "Left"), Arcs.output("right", "Right", count=2),
                                Arcs.output("back", "Back")]),
        )
        asyncio.run(NetOperations.fire(net, "Turn"))
        [reserved] = NetOperations.firings_reserved(net)
        assert reserved.room_reserved == (("Left", 1), ("Right", 1)), "Back is given back only the token it gave"
        assert holding(net, "Right") == (0, 1, 1, 2, 1)
        assert holding(net, "Back") == (0, 1, 0, 1, 1)

    def test_a_reserved_firing_holds_its_room_until_it_is_cancelled(self):
        net = build(
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int, capacity=1),
            Transition("Approve", same, waits_for_launch=True, inputs=[Arcs.take("x", "A")],
                       outputs=[Arcs.output("x", "Out")]),
            Transition("Other", same, inline=True, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("x", "Out")]),
        )

        async def go() -> None:
            reservation = await NetOperations.fire(net, "Approve")
            assert reservation is not None and reservation.reserved
            assert holding(net, "Out") == (0, 0, 1, 1, 0)
            [reserved] = NetOperations.firings_reserved(net)
            assert reserved.room_reserved == (("Out", 1),)
            assert not enabled(net, "Other")
            await NetOperations.cancel_in_flight(net)
            assert holding(net, "Out") == (0, 0, 0, 0, 1)
            assert enabled(net, "Other")

        asyncio.run(go())

    def test_a_reserved_firing_launched_lands_into_its_room(self):
        net = build(
            Place("A", int, [1]), Place("Out", int, capacity=1),
            Transition("Approve", same, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", "A")],
                       outputs=[Arcs.output("x", "Out")]),
        )

        async def go() -> None:
            await NetOperations.fire(net, "Approve")
            landed(await NetOperations.launch(net, "Approve", wait=True))
            assert holding(net, "Out") == (1, 0, 0, 1, 0)

        asyncio.run(go())

    def test_what_a_landing_does_not_use_is_free_again_at_once(self):
        def maybe(x: int) -> Optional[int]:
            return None

        net = build(
            Place("In", int, [1, 2]), Place("Out", int, capacity=1),
            Transition("Maybe", maybe, inline=True, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("x", "Out", at_least=0, at_most=1)]),
        )
        fire(net, "Maybe")
        assert holding(net, "Out") == (0, 0, 0, 0, 1)
        assert enabled(net, "Maybe")

    def test_a_port_is_one_place_fed_from_both_nets(self):
        gate: list = []

        async def go() -> None:
            gate.append(asyncio.Event())
            garage = build(
                Place("Street", int, [5]), Place("Bay", int, port=True, capacity=1),
                Transition("Park", same, inline=True, inputs=[Arcs.take("x", "Street")],
                           outputs=[Arcs.output("x", "Bay")]),
                template="Garage",
            )
            net = build(
                Place("Road", int, [1]), SubnetPlace("Garage", garage),
                Transition("Dock", gated(gate), inputs=[Arcs.take("x", "Road")],
                           outputs=[Arcs.output("x", Port("Garage", "Bay"))]),
            )
            firing = await NetOperations.fire(net, "Dock")
            assert holding(net, Port("Garage", "Bay")) == (0, 0, 1, 1, 0)
            assert holding(garage, "Bay") == (0, 0, 1, 1, 0), "the same place, seen from the subnet"
            assert not enabled(garage, "Park")
            assert refusal_in(garage, "Park") == "no room in place 'Bay': it has room for 0 and the firing needs 1"
            gate[0].set()
            await NetOperations.wait(net, [firing])
            assert garage.place("Bay").tokens == [1]
            assert not enabled(garage, "Park")
            NestedNets.take(net, Port("Garage", "Bay"))
            assert enabled(garage, "Park")
            landed(await NetOperations.fire(garage, "Park", wait=True))
            assert holding(net, Port("Garage", "Bay")) == (1, 0, 0, 1, 0)
            assert not enabled(net, "Dock")

        asyncio.run(go())

    def test_a_place_with_no_capacity_counts_what_is_out_and_reserves_no_room(self):
        gate: list = []

        async def go() -> None:
            gate.append(asyncio.Event())
            net = build(
                Place("In", int, [1, 2]), Place("Out", int),
                Transition("Move", gated(gate), inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("x", "Out")]),
            )
            firing = await NetOperations.fire(net, "Move")
            assert PlaceLimits.holding(net, "In") == Holding(present=1, out=1, coming=0, held=2, room=None)
            assert PlaceLimits.holding(net, "Out") == Holding(present=0, out=0, coming=0, held=0, room=None)
            [flying] = NetOperations.firings_in_flight(net)
            assert flying.room_reserved == ()
            gate[0].set()
            await NetOperations.wait(net, [firing])

        asyncio.run(go())

    def test_a_copy_and_a_pickle_hold_nothing_for_a_firing(self):
        net = build(
            Place("A", int, [1]), Place("Out", int, capacity=1),
            Transition("Approve", same, waits_for_launch=True, inputs=[Arcs.take("x", "A")],
                       outputs=[Arcs.output("x", "Out")]),
        )
        asyncio.run(NetOperations.fire(net, "Approve"))
        assert holding(net, "Out") == (0, 0, 1, 1, 0)
        for other in (copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
            assert holding(other, "Out") == (0, 0, 0, 0, 1), "the firing is as if never made"
            assert other.place("A").tokens == [1]
        assert holding(net, "Out") == (0, 0, 1, 1, 0)


def refusal_in(net: Net, name: str) -> str:
    """``refusal`` within a running loop: the subnet's own fire by name refused."""
    transition = net.transition_named(name)
    assert transition is not None
    why = PlaceLimits.why_held_back(net, transition, NetOperations.maps(net))
    assert why is not None
    return why


# --- the minimum and the take of all -----------------------------------------------------


class TestTheMinimum:

    def test_a_take_waits_while_it_would_leave_fewer_than_the_minimum(self):
        net = build(
            Place("Stock", int, [1, 2, 3], minimum=2), Place("Sold", int),
            Transition("Sell", same, inline=True, inputs=[Arcs.take("x", "Stock")], outputs=[Arcs.output("x", "Sold")]),
        )
        fire(net, "Sell")
        assert net.place("Stock").tokens == [2, 3]
        assert not enabled(net, "Sell")
        assert refusal(net, "Sell") == "place 'Stock' keeps 2: 2 are present and the firing would take 1"

    def test_a_weight_counts_against_the_minimum(self):
        net = build(
            Place("Stock", int, [1, 2, 3], minimum=2), Place("Sold", int),
            Transition("Sell", first, inline=True, inputs=[Arcs.take("xs", "Stock", list_of=2)],
                       outputs=[Arcs.output("x", "Sold")]),
        )
        assert refusal(net, "Sell") == "place 'Stock' keeps 2: 3 are present and the firing would take 2"

    def test_a_shortage_of_tokens_is_told_before_a_limit(self):
        net = build(
            Place("Stock", int, [1], minimum=1), Place("Sold", int),
            Transition("Sell", first, inline=True, inputs=[Arcs.take("xs", "Stock", list_of=2)],
                       outputs=[Arcs.output("x", "Sold")]),
        )
        assert refusal(net, "Sell") == "no binding"

    def test_a_place_that_starts_below_its_minimum_only_fills(self):
        net = build(
            Place("Stock", int, [1], minimum=2), Place("Yard", int, [4, 5]), Place("Sold", int),
            Transition("Sell", same, inline=True, inputs=[Arcs.take("x", "Stock")], outputs=[Arcs.output("x", "Sold")]),
            Transition("Fill", same, inline=True, inputs=[Arcs.take("x", "Yard")], outputs=[Arcs.output("x", "Stock")]),
        )
        assert not enabled(net, "Sell")
        assert refusal(net, "Sell") == "place 'Stock' keeps 2: 1 is present and the firing would take 1"
        with pytest.raises(BelowMinimumError):
            NestedNets.take(net, "Stock")
        fire(net, "Fill")
        assert not enabled(net, "Sell"), "2 present: a token leaving would leave 1"
        fire(net, "Fill")
        fire(net, "Sell")
        assert net.place("Stock").tokens == [4, 5]
        assert not enabled(net, "Sell")

    def test_a_token_being_read_is_present(self):
        gate: list = []

        async def go() -> None:
            gate.append(asyncio.Event())

            async def look(x: int, _go: int) -> int:
                await gate[0].wait()
                return x

            net = build(
                Place("Stock", int, [1, 2], minimum=1), Place("Go", int, [0]), Place("Seen", int), Place("Sold", int),
                Transition("Look", look, inputs=[Arcs.read("x", "Stock"), Arcs.take("_go", "Go")],
                           outputs=[Arcs.output("x", "Seen")]),
                Transition("Sell", same, inline=True, inputs=[Arcs.take("x", "Stock")],
                           outputs=[Arcs.output("x", "Sold")]),
            )
            firing = await NetOperations.fire(net, "Look")
            assert holding(net, "Stock")[0] == 2
            assert enabled(net, "Sell"), "the token read stays present and counts against the minimum"
            gate[0].set()
            await NetOperations.wait(net, [firing])

        asyncio.run(go())

    def test_the_enabling_degree_counts_the_minimum(self):
        net = build(
            Place("Stock", int, [1, 2, 3, 4], minimum=1), Place("Sold", int),
            Transition("Sell", same, auto_concurrency=5, inputs=[Arcs.take("x", "Stock")],
                       outputs=[Arcs.output("x", "Sold")]),
        )
        assert degree(net, "Sell") == 3


class TestTheTakeOfAll:

    def test_a_take_of_all_leaves_the_minimum(self):
        net = build(
            Place("Stock", int, [1, 2, 3, 4, 5], minimum=2), Place("Boxes", int),
            Transition("Pack", pack, inline=True, inputs=[Arcs.take("xs", "Stock", list_of="all")],
                       outputs=[Arcs.output("box", "Boxes")]),
            record_events=True,
        )
        fire(net, "Pack")
        assert net.place("Boxes").tokens == [3], "the oldest three"
        assert net.place("Stock").tokens == [4, 5]
        [launched] = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert launched.left_behind == (LeftBehind(arc="xs", left=2, place="Stock", limit="minimum"),)

    def test_the_minimum_counts_every_token_whatever_the_filter_accepts(self):
        def add(xs: list[int]) -> int:
            return sum(xs)

        net = build(
            Place("Stock", int, [10, 1, 20, 2], minimum=2), Place("Boxes", int),
            Transition("Pack", add, inline=True,
                       inputs=[Arcs.take("xs", "Stock", list_of="all", filter=Filters.function(big))],
                       outputs=[Arcs.output("box", "Boxes")]),
        )
        fire(net, "Pack")
        assert net.place("Boxes").tokens == [30], "4 present less 2 kept: both the filter accepts"
        assert net.place("Stock").tokens == [1, 2]

    def test_a_take_of_all_fills_a_place_with_a_capacity_and_leaves_the_rest(self):
        net = build(
            Place("Dock", int, [1, 2, 3, 4, 5]), Place("Truck", int, [0], capacity=3),
            Transition("Load", every, inline=True, inputs=[Arcs.take("xs", "Dock", list_of="all")],
                       outputs=[Arcs.output("xs", "Truck", count=Arcs.as_many_as("xs"))]),
            record_events=True,
        )
        fire(net, "Load")
        assert net.place("Truck").tokens == [0, 1, 2]
        assert net.place("Dock").tokens == [3, 4, 5]
        [launched] = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert launched.left_behind == (LeftBehind(arc="xs", left=3, place="Truck", limit="room"),)

    def test_a_take_of_all_counts_the_room_its_firing_frees_in_the_place_it_feeds(self):
        """``Move`` takes 2 from ``Out`` and puts there as many as it takes from ``In``:
        the 2 it takes out are room for 2 more, so it takes 4 where the room is 2."""
        def move(moved: list[int], cleared: list[int]) -> list[int]:
            return moved

        net = build(
            Place("In", int, list(range(1, 11))), Place("Out", int, [101, 102, 103], capacity=5),
            Transition("Move", move, inline=True,
                       inputs=[Arcs.take("moved", "In", list_of="all"), Arcs.take("cleared", "Out", list_of=2)],
                       outputs=[Arcs.output("out", "Out", count=Arcs.as_many_as("moved"))]),
            record_events=True,
        )
        fire(net, "Move")
        assert net.place("Out").tokens == [103, 1, 2, 3, 4]
        assert net.place("In").tokens == [5, 6, 7, 8, 9, 10]
        [launched] = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert launched.left_behind == (LeftBehind(arc="moved", left=6, place="Out", limit="room"),)

    def test_a_take_of_all_passed_on_to_its_own_place_is_not_held_back_by_room(self):
        def keep(xs: list[int]) -> list[PassOn]:
            return [PassOn(x) for x in xs]

        net = build(
            Place("Ring", int, [1, 2, 3], capacity=3),
            Transition("Turn", keep, inline=True, inputs=[Arcs.take("xs", "Ring", list_of="all", at_least=1)],
                       outputs=[Arcs.output("xs", "Ring", passes_on="xs")]),
        )
        assert enabled(net, "Turn")
        fire(net, "Turn")
        assert net.place("Ring").tokens == [1, 2, 3]

    def test_a_take_of_all_with_a_least_waits_while_it_cannot_take_that_many(self):
        net = build(
            Place("Stock", int, [1, 2, 3], minimum=2), Place("Boxes", int),
            Transition("Pack", pack, inline=True, inputs=[Arcs.take("xs", "Stock", list_of="all", at_least=2)],
                       outputs=[Arcs.output("box", "Boxes")]),
        )
        assert not enabled(net, "Pack")
        assert refusal(net, "Pack") == "place 'Stock' keeps 2: 3 are present and the firing would take 2"

    def test_a_take_of_all_with_a_least_waits_for_room(self):
        net = build(
            Place("Dock", int, [1, 2, 3]), Place("Truck", int, [0, 0], capacity=3),
            Transition("Load", every, inline=True,
                       inputs=[Arcs.take("xs", "Dock", list_of="all", at_least=2)],
                       outputs=[Arcs.output("xs", "Truck", count=Arcs.as_many_as("xs"))]),
        )
        assert refusal(net, "Load") == "no room in place 'Truck': it has room for 1 and the firing needs 2"

    @pytest.mark.parametrize("limit", ["minimum", "room", None])
    @pytest.mark.parametrize("read", [1, 4])
    def test_a_take_of_all_a_limit_bounds_waits_only_for_a_token_it_would_take_being_read(self, limit, read):
        """Of the tokens 1 to 4, a limit leaves the take the oldest two; a firing in
        flight reads token 1 or token 4. A take a limit bounds waits only while it
        reads one the take would take; a take no limit bounds waits while it reads
        any."""
        gate: list = []

        def is_read(x: int) -> bool:
            return x == read

        async def go() -> None:
            gate.append(asyncio.Event())

            async def look(x: int, _go: int) -> int:
                await gate[0].wait()
                return x

            if limit == "room":
                out, pack_function = Arcs.output("xs", "Boxes", count=Arcs.as_many_as("xs")), every
            else:
                out, pack_function = Arcs.output("box", "Boxes"), pack
            net = build(
                Place("Stock", int, [1, 2, 3, 4], minimum=2 if limit == "minimum" else 0),
                Place("Boxes", int, capacity=2 if limit == "room" else None),
                Place("Go", int, [0]), Place("Seen", int),
                Transition("Look", look, inputs=[Arcs.read("x", "Stock", filter=Filters.function(is_read)),
                                                 Arcs.take("_go", "Go")],
                           outputs=[Arcs.output("x", "Seen")]),
                Transition("Pack", pack_function, inline=True, inputs=[Arcs.take("xs", "Stock", list_of="all")],
                           outputs=[out]),
            )
            looking = await NetOperations.fire(net, "Look")
            waits = limit is None or read == 1
            standing = TransitionStatuses.of(net, net.transitions[1].name).enabling
            assert standing.enabled and standing.waiting_for_free_token == waits
            if waits:
                with pytest.raises(TokensBeingReadError, match="reads a token it would take"):
                    await NetOperations.fire(net, "Pack")
            else:
                landed(await NetOperations.fire(net, "Pack", wait=True))
                assert net.place("Stock").tokens == [3, 4], "the oldest two taken, the token read left behind"
            gate[0].set()
            await NetOperations.wait(net, [looking])

        asyncio.run(go())

    def test_a_take_of_all_with_no_least_is_never_held_back_and_may_take_none(self):
        net = build(
            Place("Stock", int, [1], minimum=2), Place("Boxes", int),
            Transition("Pack", pack, inline=True, inputs=[Arcs.take("xs", "Stock", list_of="all")],
                       outputs=[Arcs.output("box", "Boxes")]),
        )
        assert enabled(net, "Pack")
        fire(net, "Pack")
        assert net.place("Boxes").tokens == [0]
        assert net.place("Stock").tokens == [1]


# --- what a limit holds back -------------------------------------------------------------


class TestHeldBack:

    def test_a_transition_held_back_holds_back_nothing_of_lower_priority(self):
        net = build(
            Place("A", int, [1]), Place("B", int, [2]), Place("Full", int, [0], capacity=1), Place("Out", int),
            Transition("Urgent", same, priority=5, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("x", "Full")]),
            Transition("Routine", same, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("x", "Out")]),
        )
        statuses = TransitionStatuses.of_net(net)
        assert not statuses["Urgent"].enabling.enabled
        assert statuses["Routine"].firable and statuses["Routine"].outranked_by is None

    def test_a_timed_transition_held_back_has_no_start_and_its_wait_does_not_run(self):
        import datetime

        from petritype import Clock, Timings

        nine = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
        net = build(
            Place("In", int, [1]), Place("Out", int, [0], capacity=1),
            Transition("Ping", same, inline=True, timing=Timings.after(datetime.timedelta(seconds=5)),
                       inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("x", "Out")]),
            clock=Clock.simulated(nine),
        )
        assert TransitionStatuses.of(net, "Ping").enabled_since is None
        NetOperations.advance(net, by=datetime.timedelta(seconds=10))
        NestedNets.take(net, "Out")
        ping = TransitionStatuses.of(net, "Ping")
        assert ping.enabled_since == nine + datetime.timedelta(seconds=10)
        assert ping.due == nine + datetime.timedelta(seconds=15)

    def test_the_enabling_degree_counts_room(self):
        net = build(
            Place("In", int, [1, 2, 3, 4]), Place("Out", int, capacity=2),
            Transition("Move", same, auto_concurrency=4, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("x", "Out")]),
        )
        assert degree(net, "Move") == 2

    def test_a_maximal_step_launches_only_what_fits(self):
        net = build(
            Place("In", int, [1, 2, 3, 4]), Place("Out", int, capacity=3),
            Transition("Move", same, inline=True, auto_concurrency=4, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("x", "Out")]),
        )
        firings = asyncio.run(NetOperations.step(net))
        assert len(firings) == 3
        assert net.place("Out").tokens == [1, 2, 3]
        assert net.place("In").tokens == [4]

    def test_a_run_stops_where_the_places_are_full(self):
        net = build(
            Place("In", int, [1, 2, 3, 4, 5]), Place("Out", int, capacity=2),
            Transition("Move", same, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("x", "Out")]),
        )
        summary = asyncio.run(Runner.run(RunContext(net=net)))
        assert summary.quiesced
        assert net.place("Out").tokens == [1, 2]


# --- writes from outside a firing --------------------------------------------------------


class TestWritesFromOutside:

    def a_net(self) -> Net:
        return build(Place("Shelf", int, [1, 2], capacity=3, minimum=2), record_events=True)

    def test_a_put_over_the_capacity_is_refused_whole(self):
        net = self.a_net()
        with pytest.raises(PlaceFullError) as refused:
            NestedNets.put(net, "Shelf", [3, 4])
        assert str(refused.value) == (
            "a put into place 'Shelf' is refused: place 'Shelf' has a capacity of 3 and holds 2, so it has room for 1 "
            "and not for 2"
        )
        error = refused.value
        assert (error.place, error.capacity, error.held, error.present, error.adding) == ("Shelf", 3, 2, 2, 2)
        assert net.place("Shelf").tokens == [1, 2] and net.drain_events() == []

    def test_an_extend_and_a_set_tokens_over_the_capacity_are_refused(self):
        net = self.a_net()
        with pytest.raises(PlaceFullError, match="an Extend at place 'Shelf' is refused"):
            apply(net, Extend("Shelf", [3, 4]))
        with pytest.raises(PlaceFullError, match="a SetTokens at place 'Shelf' is refused"):
            apply(net, SetTokens("Shelf", [5, 6, 7, 8]))
        assert net.place("Shelf").tokens == [1, 2]
        apply(net, SetTokens("Shelf", [5, 6, 7]))
        assert net.place("Shelf").tokens == [5, 6, 7]

    def test_a_refused_command_is_dropped_and_logged_unless_strict(self, caplog):
        net = self.a_net()
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Extend("Shelf", [3, 4]))
        Runner.drain_inbox(ctx)
        assert net.place("Shelf").tokens == [1, 2]
        assert "has room for 1 and not for 2" in caplog.text

    def test_a_removal_below_the_minimum_is_refused_whole(self):
        net = self.a_net()
        [first, _second] = net.place("Shelf").token_ids
        for act in (lambda: NestedNets.take(net, "Shelf"), lambda: NestedNets.remove(net, "Shelf", first)):
            with pytest.raises(BelowMinimumError) as refused:
                act()
            assert "is refused: place 'Shelf' keeps 2, and it would be left with 1 of the 2 present" in str(refused.value)
        with pytest.raises(BelowMinimumError, match="a SetTokens at place 'Shelf' is refused") as refused_command:
            apply(net, SetTokens("Shelf", []))
        assert net.place("Shelf").tokens == [1, 2] and refusals_told(net) == [refused_command.value]

    def test_a_set_tokens_that_leaves_more_than_before_is_allowed_below_the_minimum(self):
        net = build(Place("Shelf", int, [1], minimum=3))
        apply(net, SetTokens("Shelf", [7, 8]))
        assert net.place("Shelf").tokens == [7, 8]
        with pytest.raises(BelowMinimumError):
            apply(net, SetTokens("Shelf", [9]))

    def test_a_replacement_keeps_the_count_and_is_allowed(self):
        net = build(Place("Shelf", int, [1, 2], capacity=2, minimum=2))
        NestedNets.replace(net, "Shelf", net.place("Shelf").token_ids[0], 5)
        assert net.place("Shelf").tokens == [5, 2]

    def test_a_load_restores_below_a_minimum_and_never_over_a_capacity(self):
        net = build(Place("Shelf", int, [1, 2], capacity=3, minimum=2), Place("Bin", int, [9]))
        NetJson.import_marking(net, {"Shelf": [5], "Bin": []})
        assert net.place("Shelf").tokens == [5]
        with pytest.raises(PlaceFullError, match="a load is refused: place 'Shelf' has a capacity of 3"):
            NetJson.import_marking(net, {"Shelf": [1, 2, 3, 4], "Bin": [1]})
        assert net.place("Shelf").tokens == [5] and net.place("Bin").tokens == [], "refused whole"

    def test_a_load_into_a_subnet_over_a_capacity_is_refused_whole(self):
        garage = build(Place("Bay", int, port=True, capacity=1), template="Garage")
        net = build(Place("Road", int, [1]), SubnetPlace("Garage", garage))
        saved = NetJson.save(net)
        saved["marking"]["Garage"][0]["marking"]["Bay"] = [1, 2]
        saved["marking"]["Road"] = []
        with pytest.raises(PlaceFullError, match="a load of subnet place 'Garage' is refused: place 'Bay'"):
            NetJson.load_into(net, saved)
        assert net.place("Road").tokens == [1]

    def test_a_net_built_with_its_tokens_below_the_minimum_saves_and_loads(self):
        net = build(Place("Shelf", int, [1], minimum=2))
        NetJson.load_into(net, NetJson.save(net))
        assert net.place("Shelf").tokens == [1]


# --- a transition function's writes into a net its token carries -------------------------


def a_depot(
    function: Any, *, capacity: Optional[int] = None, minimum: int = 0, tokens: tuple = (), most: Optional[int] = None,
) -> tuple[Net, Net]:
    """A net whose ``Work`` takes the garage, a net its token carries, and runs
    ``function`` on it, passing it on; the garage's port ``Bays`` has the limits given,
    and the arc's reach declares ``most`` there, a port with a capacity needing one, and
    any number removed."""
    garage = build(Place("Bays", int, list(tokens), port=True, capacity=capacity, minimum=minimum), template="Garage")
    reach = (
        Arcs.reach("Bays", at_most="any", removes_at_most="any") if most is None
        else Arcs.reach("Bays", at_most=most, removes_at_most="any")
    )
    net = build(
        Place("Garages", Net, [garage], nested=True),
        Transition("Work", function, inline=True, inputs=[Arcs.take("garage_net", "Garages", reaches=(reach,))],
                   outputs=[Arcs.output("garage_net", "Garages", passes_on="garage_net")]),
    )
    return net, garage


def fails(net: Net) -> TransitionFailedError:
    async def go() -> TransitionFailedError:
        firing = await NetOperations.fire(net, wait=True)
        assert firing is not None and firing.outcome is not None and not firing.outcome.landed
        error = firing.outcome.error
        assert isinstance(error, TransitionFailedError)
        return error

    return asyncio.run(go())


class TestWhatATransitionFunctionWrites:

    def test_a_transition_function_s_put_is_checked_counting_its_earlier_writes(self):
        """The firing reserved room for the reach's most as it took the garage, so
        the put beyond it is refused by the reach, counting the earlier put."""
        caught: list[Exception] = []

        def work(garage_net: Net) -> PassOn:
            NestedNets.put(garage_net, "Bays", [1])
            try:
                NestedNets.put(garage_net, "Bays", [2])
            except ValueError as error:
                caught.append(error)
            return PassOn(garage_net)

        net, garage = a_depot(work, capacity=2, tokens=(0,), most=1)
        error = fails(net)
        assert len(caught) == 1
        assert (
            "a put into place 'Bays' is refused: input arc 'garage_net' reaches place 'Bays' of net 'Garage' with 0..1, "
            "and the transition function would put 2 there"
        ) in str(caught[0])
        assert error.__cause__ is caught[0], "the refusal, caught by the transition function, fails its firing"
        assert garage.place("Bays").tokens == [0], "nothing lands"

    def test_a_transition_function_s_put_beyond_the_capacity_is_refused_where_its_reach_reserved_no_room(self):
        """A net that changed after it arrived, its port given a capacity, takes a
        put no room was reserved for as it is made: refused, the firing failing."""
        caught: list[Exception] = []

        def work(garage_net: Net) -> PassOn:
            try:
                NestedNets.put(garage_net, "Bays", [1])
            except ValueError as error:
                caught.append(error)
            return PassOn(garage_net)

        net, garage = a_depot(work, tokens=(0,))
        object.__setattr__(garage.place("Bays"), "capacity", 2)  # behind the library's back, as no program can
        error = fails(net)
        assert "has a capacity of 2, and input arc 'garage_net' reaches it with no most" in str(caught[0])
        assert error.__cause__ is caught[0] and garage.place("Bays").tokens == [0]

    def test_a_transition_function_s_writes_within_the_capacity_land(self):
        def work(garage_net: Net) -> PassOn:
            NestedNets.take(garage_net, "Bays")
            NestedNets.put(garage_net, "Bays", [1, 2])
            return PassOn(garage_net)

        net, garage = a_depot(work, capacity=3, tokens=(0,), most=2)
        fire(net)
        assert garage.place("Bays").tokens == [1, 2]

    def test_a_transition_function_s_removal_is_checked_against_the_minimum_as_its_firing_lands(self):
        """Not as it is made: the take is not refused, and the firing fails as it lands."""
        taken: list = []

        def work(garage_net: Net) -> PassOn:
            taken.append(NestedNets.take(garage_net, "Bays", 2))
            return PassOn(garage_net)

        net, garage = a_depot(work, minimum=1, tokens=(1, 2))
        error = fails(net)
        assert taken == [[1, 2]], "the take was not refused"
        assert isinstance(error.__cause__, BelowMinimumError)
        assert str(error.__cause__) == (
            "landing the transition function's writes into net 'Garage' is refused: place 'Bays' keeps 1, and it would "
            "be left with 0 of the 2 present. A transition function's removal is checked against the minimum as its "
            "firing lands, so a function that removes puts others there before it returns"
        )
        assert garage.place("Bays").tokens == [1, 2]

    def test_a_transition_function_s_set_tokens_is_judged_whole(self):
        def work(garage_net: Net) -> PassOn:
            ctx = RunContext(net=garage_net, inbox=asyncio.Queue(), strict=True)
            ctx.inbox.put_nowait(SetTokens("Bays", [7, 8]))
            Runner.drain_inbox(ctx)
            return PassOn(garage_net)

        net, garage = a_depot(work, capacity=4, minimum=2, tokens=(1, 2), most=2)
        fire(net)
        assert garage.place("Bays").tokens == [7, 8]


# --- what a net tells --------------------------------------------------------------------


class TestWhatANetTells:

    def test_a_firing_tells_its_room_and_what_it_left_behind(self):
        gate: list = []

        async def go() -> None:
            gate.append(asyncio.Event())

            async def load(xs: list[int]) -> list[int]:
                await gate[0].wait()
                return xs

            net = build(
                Place("Dock", int, [1, 2, 3, 4]), Place("Truck", int, capacity=3),
                Transition("Load", load, inputs=[Arcs.take("xs", "Dock", list_of="all")],
                           outputs=[Arcs.output("xs", "Truck", count=Arcs.as_many_as("xs"))]),
            )
            firing = await NetOperations.fire(net, "Load")
            [flying] = NetOperations.firings_in_flight(net)
            assert isinstance(flying, FiringInFlight)
            assert flying.room_reserved == (("Truck", 3),)
            assert flying.left_behind == (LeftBehind("xs", 1, "Truck", "room"),)
            assert holding(net, "Truck") == (0, 0, 3, 3, 0)
            gate[0].set()
            await NetOperations.wait(net, [firing])

        asyncio.run(go())

    def test_a_reservation_tells_what_it_left_behind(self):
        net = build(
            Place("Stock", int, [1, 2, 3], minimum=1), Place("Boxes", int),
            Transition("Pack", pack, waits_for_launch=True, inputs=[Arcs.take("xs", "Stock", list_of="all")],
                       outputs=[Arcs.output("box", "Boxes")]),
            record_events=True,
        )
        asyncio.run(NetOperations.fire(net, "Pack"))
        [reserved] = [event for event in net.drain_events() if isinstance(event, Reserved)]
        assert reserved.left_behind == (LeftBehind("xs", 1, "Stock", "minimum"),)
        [firing] = NetOperations.firings_reserved(net)
        assert firing.left_behind == reserved.left_behind
        assert firing.room_reserved == (), "Boxes has no capacity"

    def test_a_take_that_left_nothing_tells_nothing(self):
        net = build(
            Place("Stock", int, [1, 2], minimum=1), Place("Boxes", int),
            Transition("Pack", pack, inline=True,
                       inputs=[Arcs.take("xs", "Stock", list_of="all", filter=Filters.function(big))],
                       outputs=[Arcs.output("box", "Boxes")]),
            record_events=True,
        )
        fire(net, "Pack")
        [launched] = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert launched.left_behind == ()


# --- a net without limits pays nothing ---------------------------------------------------


class TestANetWithoutLimits:

    def test_a_net_without_limits_never_asks_the_limits(self, monkeypatch):
        def asked(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("a net without limits asked the limits")

        # Worked out once for the net, as its maps are, the plan of its limits is
        # empty, and a refusal's ``why_held_back`` finds none there; nothing else of
        # the limits is asked.
        for name in ("_bounds", "_held_back", "_holds", "_set_aside", "_reserve", "_room", "_coming", "_took"):
            monkeypatch.setattr(PlaceLimits, name, staticmethod(asked))
        gate: list = []

        async def go() -> None:
            gate.append(asyncio.Event())
            net = build(
                Place("In", int, [1, 2, 3]), Place("Mid", int), Place("Out", int),
                Transition("Move", same, inline=True, auto_concurrency=3, inputs=[Arcs.take("x", "In")],
                           outputs=[Arcs.output("x", "Mid")]),
                Transition("Pack", gated(gate), inputs=[Arcs.take("x", "Mid")], outputs=[Arcs.output("x", "Out")]),
                Transition("Hold", same, waits_for_launch=True, inputs=[Arcs.take("x", "Out")],
                           outputs=[Arcs.output("x", "In")]),
            )
            assert degree(net, "Move") == 3
            await NetOperations.step(net)
            firing = await NetOperations.fire(net, "Pack")
            with pytest.raises(NotEnabledError):
                await NetOperations.fire(net, "Hold")
            NestedNets.put(net, "In", [4])
            NestedNets.take(net, "In")
            gate[0].set()
            await NetOperations.wait(net, [firing])
            await NetOperations.fire(net, "Hold")
            await NetOperations.cancel_in_flight(net)
            NetJson.import_marking(net, NetJson.export_marking(net))
            copy.deepcopy(net)

        asyncio.run(go())

    def test_a_change_reaches_no_transition_that_only_feeds_a_place_with_no_capacity(self):
        net = build(
            Place("In", int, [1]), Place("Out", int), Place("Capped", int, capacity=2),
            Transition("Move", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("x", "Out")]),
            Transition("Fill", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("x", "Capped")]),
        )
        index = KeptAnswers.index(net)
        assert id(net.place("Out")) not in index.by_place
        assert index.by_place[id(net.place("Capped"))] == ("Fill",)


# --- the drawing -------------------------------------------------------------------------


class TestTheDrawing:

    def test_the_limits_are_written_under_the_name(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel
        from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

        assert NodeLabel.limit_lines(Place("Shelf", int, [1], capacity=5, minimum=2)) == ["capacity 5", "keeps 2"]
        assert NodeLabel.limit_lines(Place("Bin", int, [1])) == []
        assert NodeLabel.limit_lines(Place("Pile", int, [1], minimum=1)) == ["keeps 1"]
        net = build(
            Place("Shelf", int, [1], capacity=5, minimum=1), Place("Out", int),
            Transition("Move", same, waits_for_launch=True, inputs=[Arcs.take("x", "Shelf")],
                       outputs=[Arcs.output("x", "Out")]),
        )
        label = NodeLabel.default_place(net.place("Shelf"))
        assert label == "Shelf\n(int)\ncapacity 5\nkeeps 1\n1"
        assert SimpleGraphvizVisualization.place_node_label(net.place("Shelf")) == label

    def test_what_firings_hold_is_written_where_there_is_a_capacity(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import NodeLabel

        def twice(x: int) -> list[int]:
            return [x, x]

        net = build(
            Place("Shelf", int, [1, 2, 3], capacity=5), Place("Out", int, capacity=4),
            Transition("Move", twice, waits_for_launch=True, inputs=[Arcs.take("x", "Shelf")],
                       outputs=[Arcs.output("x", "Shelf", count=2)]),
            Transition("Ship", same, waits_for_launch=True, inputs=[Arcs.take("x", "Shelf")],
                       outputs=[Arcs.output("x", "Out")]),
        )
        asyncio.run(NetOperations.fire(net, "Move"))
        assert NodeLabel.limit_lines(net.place("Shelf")) == ["capacity 5", "2 here, 1 out, 1 coming"]
        asyncio.run(NetOperations.fire(net, "Ship"))
        assert NodeLabel.limit_lines(net.place("Shelf")) == ["capacity 5", "1 here, 2 out, 1 coming"]
        assert NodeLabel.limit_lines(net.place("Out")) == ["capacity 4", "1 coming"]


# --- the protocol runner, until the wire carries the limits ------------------------------


def shelf() -> Net:
    """A net for the protocol runner: a port ``Shelf`` of capacity 1, holding one, and
    a transition that would move its token into a full place."""
    return NetOperations.build([
        Place("Shelf", int, [1], port=True, capacity=1), Place("Full", int, [0], capacity=1),
        Transition("Move", same, inline=True, inputs=[Arcs.take("x", "Shelf")], outputs=[Arcs.output("x", "Full")]),
    ])


class TestThroughTheRunner:

    def test_an_inject_into_a_full_place_and_a_fire_held_back_are_refused_with_the_library_s_words(self):
        """An inject into a full place is refused ``place_full``, in the library's
        words naming the inject, and nothing is added; a firing a limit holds back is
        not enabled, and says why."""
        from petritype.runner.owner import Owner
        from petritype.runner.registry import Registry

        async def go() -> tuple[dict, dict, dict]:
            owner = Owner(Registry.from_factories([shelf]))
            await owner.handle({"id": "1", "method": "load", "params": {"net": "shelf"}})
            injected = (await owner.handle({"id": "2", "method": "inject", "params": {"place": "Shelf", "token": 2}}))
            fired = (await owner.handle({"id": "3", "method": "fire", "params": {"transition": "Move"}}))
            state = (await owner.handle({"id": "4", "method": "get_state"})).lines[-1]["result"]
            return injected.lines[-1], fired.lines[-1], state

        injected, fired, state = asyncio.run(go())
        assert injected["error"]["code"] == "place_full"
        assert injected["error"]["message"] == (
            "an inject at place 'Shelf' is refused: place 'Shelf' has a capacity of 1 and holds 1, so it has room "
            "for 0 and not for 1"
        )
        assert fired["error"]["code"] == "not_enabled"
        assert "no room in place 'Full': it has room for 0 and the firing needs 1" in fired["error"]["message"]
        assert state["marking"]["places"]["Shelf"]["count"] == 1, "nothing added"
