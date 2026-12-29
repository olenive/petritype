"""A binding function decides the arcs of all it asks for as ``Candidates``: it is
asked within the search for a binding once the engine has picked the tokens of the
other arcs, handed what a guard is handed, the free tokens each arc it decides may
take, oldest first, and the level of each place it names; and the engine judges its
answer against every limit, never cutting it (``Bindings._search_deciding``).

The worked examples of the rules are here, a designer's function standing in for
each standard one: ``Merge`` (two arcs of all into one place with a capacity) and
``Fire`` (pots and the fuel to fire them, the fuel here a place of tokens)."""

from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, HeldBack, Launched, LeftBehind, Level, NestedNets, Net,
    NetOperations,
    NotEnabledError, PassOn, Place, PlaceLimits, Priorities, Reserved, Results, RunContext, Runner, Transition,
    TransitionStatuses,
)
from petritype.core.net_components import EnablingDegrees

pytestmark = pytest.mark.asyncio


def status(net: Net, name: str):
    return TransitionStatuses.of_net(net)[name]


def tokens(net: Net) -> dict[str, list[Any]]:
    return {place.name: list(place.tokens) for place in net.places}


# --- Merge: two arcs of all sharing a room ---------------------------------------------------


def merge(a: list[str], b: list[str]) -> Results:
    return Results(from_a=[PassOn(token) for token in a], from_b=[PassOn(token) for token in b])


def in_declaration_order(a: Candidates[str], b: Candidates[str], from_a: Level) -> Optional[dict[str, list[str]]]:
    """``declaration_order()`` for two arcs of all of least 1 into ``C``: each takes as
    much as fits, leaving the later one its least."""
    room = from_a.room or 0
    took_a = min(len(a), room - 1)
    took_b = min(len(b), room - took_a)
    return {"a": list(a)[:took_a], "b": list(b)[:took_b]}


def b_then_a(b: Candidates[str], a: Candidates[str], from_a: Level) -> Optional[dict[str, list[str]]]:
    """``declaration_order()`` with ``b`` declared before ``a``."""
    room = from_a.room or 0
    took_b = min(len(b), room - 1)
    took_a = min(len(a), room - took_b)
    return {"b": list(b)[:took_b], "a": list(a)[:took_a]}


def in_even_shares(a: Candidates[str], b: Candidates[str], from_a: Level) -> Optional[dict[str, list[str]]]:
    """``even_shares()``: each its least, then the room left dealt one token at a time,
    in declaration order, to each arc that can take more."""
    room = from_a.room or 0
    shares = {"a": 1, "b": 1}
    left = room - 2
    while left > 0 and (shares["a"] < len(a) or shares["b"] < len(b)):
        for name, handed in (("a", a), ("b", b)):
            if left > 0 and shares[name] < len(handed):
                shares[name] += 1
                left -= 1
    return {"a": list(a)[:shares["a"]], "b": list(b)[:shares["b"]]}


def as_much_of_a_as_fits(a: Candidates[str], from_a: Level, b_least: int) -> Optional[dict[str, list[str]]]:
    """``as_much_as_fits("a")``: ``a`` alone, as much as fits beside ``b``'s least, a
    parameter here, which the standard function reads from the arc."""
    took = min(len(a), (from_a.room or 0) - b_least)
    return {"a": list(a)[:took]} if took >= 1 else None


def merging(function: Any, c: tuple[str, ...] = (), b_first: bool = False) -> Net:
    """``A`` holds a1 a2 a3, ``B`` b1 to b4, ``C`` has capacity 5 and holds ``c``;
    ``Merge`` takes all from each, at least 1, and passes them on into ``C``."""
    a, b = Arcs.take("a", "A", list_of="all", at_least=1), Arcs.take("b", "B", list_of="all", at_least=1)
    return NetOperations.build([
        Place("A", str, ["a1", "a2", "a3"]), Place("B", str, ["b1", "b2", "b3", "b4"]),
        Place("C", str, list(c), capacity=5),
        Transition(
            "Merge", merge, inline=True,
            binding_function=None if function is None else BindingFunctions.function(function),
            inputs=[b, a] if b_first else [a, b],
            outputs=[Arcs.output("from_a", "C", passes_on="a"), Arcs.output("from_b", "C", passes_on="b")],
        ),
    ], params={"b_least": 1}, record_events=True)


class TestMerge:
    async def test_with_none_the_net_is_refused_when_built_since_the_default_would_not_settle_the_room(self):
        with pytest.raises(ValueError, match="transition 'Merge' leaves reset arcs 'a' and 'b' to the default, and "
                                             "output arcs into place 'C', which has a capacity of 5, follow the "
                                             "numbers of both"):
            merging(None)

    async def test_declaration_order_takes_three_then_two(self):
        net = merging(in_declaration_order)
        await NetOperations.fire(net)
        assert tokens(net) == {"A": [], "B": ["b3", "b4"], "C": ["a1", "a2", "a3", "b1", "b2"]}
        assert not status(net, "Merge").enabling.enabled, "a finds none"
        assert status(net, "Merge").held_back is None, "no limit holds it back: a has no token"

    async def test_even_shares_deals_the_room_left_a_b_a(self):
        net = merging(in_even_shares)
        await NetOperations.fire(net)
        assert tokens(net) == {"A": [], "B": ["b3", "b4"], "C": ["a1", "a2", "a3", "b1", "b2"]}

    async def test_as_much_as_fits_decides_a_alone_and_b_takes_what_is_left_by_the_default(self):
        net = merging(as_much_of_a_as_fits)
        await NetOperations.fire(net)
        assert tokens(net) == {"A": [], "B": ["b3", "b4"], "C": ["a1", "a2", "a3", "b1", "b2"]}
        [launched] = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert launched.left_behind == (LeftBehind(arc="b", left=2, place="C", limit="room"),), (
            "the default tells what the room left behind; the function's arc tells nothing"
        )

    @pytest.mark.parametrize("function, b_first, a_took, b_took", [
        (in_declaration_order, False, 3, 1), (in_even_shares, False, 2, 2), (as_much_of_a_as_fits, False, 3, 1),
        (b_then_a, True, 1, 3),
    ])
    async def test_with_a_token_in_c_they_part(self, function, b_first, a_took, b_took):
        net = merging(function, ("c0",), b_first=b_first)
        await NetOperations.fire(net)
        a = ["a1", "a2", "a3"][:a_took]
        b = ["b1", "b2", "b3", "b4"][:b_took]
        assert tokens(net)["C"] == ["c0", *a, *b], "arc by arc in the order the output arcs are declared"
        assert tokens(net)["A"] == ["a1", "a2", "a3"][a_took:] and tokens(net)["B"] == ["b1", "b2", "b3", "b4"][b_took:]


# --- Fire: pots and the fuel to fire them ----------------------------------------------------


def fire_pots(pots: list[str], burn: list[int]) -> list[PassOn[str]]:
    return [PassOn(pot) for pot in pots]


def fuel_for(pots: Candidates[str], burn: Candidates[int]) -> Optional[dict[str, list[Any]]]:
    """Two fuel fire a pot."""
    n = min(len(pots), burn.level.available // 2)
    return {"pots": list(pots)[:n], "burn": list(burn)[:2 * n]} if n else None


def every_fuel_for(pots: Candidates[str], burn: Candidates[int]) -> Optional[dict[str, list[Any]]]:
    """A slip: every fuel token, whatever the pots need."""
    n = min(len(pots), len(burn) // 2)
    return {"pots": list(pots)[:n], "burn": list(burn)} if n else None


def kiln(function: Any, fuel: int = 7, minimum: int = 0) -> Net:
    """``Kiln`` holds p1 to p5, ``Fuel`` ``fuel`` tokens; ``Fire`` takes all pots, at
    least 1, and all fuel, and passes the pots on into ``Fired``."""
    return NetOperations.build([
        Place("Kiln", str, ["p1", "p2", "p3", "p4", "p5"]), Place("Fuel", int, list(range(fuel)), minimum=minimum),
        Place("Fired", str),
        Transition(
            "Fire", fire_pots, inline=True,
            binding_function=None if function is None else BindingFunctions.function(function),
            inputs=[Arcs.take("pots", "Kiln", list_of="all", at_least=1), Arcs.take("burn", "Fuel", list_of="all")],
            outputs=[Arcs.output("fired", "Fired", passes_on="pots")],
        ),
    ], exposed=True)


class TestFire:
    async def test_two_fuel_fire_a_pot(self):
        net = kiln(fuel_for)
        await NetOperations.fire(net)
        assert tokens(net) == {"Kiln": ["p4", "p5"], "Fuel": [6], "Fired": ["p1", "p2", "p3"]}

    async def test_with_one_fuel_left_nothing_can_move_until_fuel_comes(self):
        net = kiln(fuel_for)
        await NetOperations.fire(net)
        assert not status(net, "Fire").enabling.enabled
        assert status(net, "Fire").held_back is None
        NestedNets.put(net, "Fuel", list(range(7, 14)))
        await NetOperations.fire(net)
        assert tokens(net) == {"Kiln": [], "Fuel": [10, 11, 12, 13], "Fired": ["p1", "p2", "p3", "p4", "p5"]}

    async def test_a_slip_past_what_is_available_is_held_back_by_the_minimum_not_cut(self):
        net = kiln(every_fuel_for, minimum=1)
        assert not status(net, "Fire").enabling.enabled
        assert status(net, "Fire").held_back == HeldBack(limit="minimum", arc="burn", place="Fuel", asked=7, had=6)
        with pytest.raises(NotEnabledError) as refused:
            await NetOperations.fire(net, "Fire")
        assert refused.value.why == "place 'Fuel' keeps 1: 7 are present and the firing would take 7"
        assert tokens(net)["Fuel"] == list(range(7)), "nothing taken"

    async def test_the_default_takes_every_pot_whatever_the_fuel(self):
        net = kiln(None)
        await NetOperations.fire(net)
        assert tokens(net) == {"Kiln": [], "Fuel": [], "Fired": ["p1", "p2", "p3", "p4", "p5"]}


# --- Judged against every limit, never cut ---------------------------------------------------


def keep(xs: list[int]) -> int:
    return len(xs)


def answering(answer: Any) -> Any:
    def chosen(xs: Candidates[int]) -> Any:
        return answer(list(xs)) if callable(answer) else answer
    return chosen


def taking(answer: Any, place: Optional[Place] = None, at_least: int = 0, **more: Any) -> Net:
    """``Take`` takes all from ``Stock`` (1 to 4 unless ``place`` is given), at least
    ``at_least``, decided by a function that answers ``answer``, a value or a function
    of the candidates, and puts their count in ``Out``."""
    return NetOperations.build([
        place if place is not None else Place("Stock", int, [1, 2, 3, 4]), Place("Out", int),
        Transition(
            "Take", keep, inline=True, binding_function=BindingFunctions.function(answering(answer), name="chosen"),
            inputs=[Arcs.take("xs", "Stock", list_of="all", at_least=at_least)],
            outputs=[Arcs.output("count", "Out")], **more,
        ),
    ], record_events=True)


class TestJudged:
    async def test_an_answer_below_the_arc_s_least_is_no_binding(self):
        net = taking(lambda xs: {"xs": xs[:1]}, at_least=2)
        assert not status(net, "Take").enabling.enabled
        assert status(net, "Take").held_back is None

    async def test_none_says_nothing_can_move(self):
        net = taking(None)
        assert not status(net, "Take").enabling.enabled

    async def test_no_token_is_a_binding_as_the_default_s_is(self):
        net = taking(lambda xs: {"xs": []})
        await NetOperations.fire(net)
        assert tokens(net) == {"Stock": [1, 2, 3, 4], "Out": [0]}

    async def test_an_answer_past_the_minimum_is_held_back_naming_the_place(self):
        net = taking(lambda xs: {"xs": xs[:3]}, Place("Stock", int, [1, 2, 3, 4], minimum=2))
        assert status(net, "Take").held_back == HeldBack(limit="minimum", arc="xs", place="Stock", asked=3, had=2)
        with pytest.raises(NotEnabledError) as refused:
            await NetOperations.fire(net, "Take")
        assert refused.value.why == "place 'Stock' keeps 2: 4 are present and the firing would take 3"

    async def test_an_answer_within_the_minimum_takes_all_it_says(self):
        net = taking(lambda xs: {"xs": xs[:2]}, Place("Stock", int, [1, 2, 3, 4], minimum=2))
        await NetOperations.fire(net)
        assert tokens(net) == {"Stock": [3, 4], "Out": [2]}
        [launched] = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert launched.left_behind == (), "no limit cut the arc the function decides"

    async def test_an_answer_past_the_room_is_held_back_naming_the_place(self):
        def everything(xs: Candidates[int]) -> dict[str, list[int]]:
            return {"xs": list(xs)}

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4]), Place("Out", int, [0], capacity=3),
            Transition("Move", keep_all, inline=True, binding_function=BindingFunctions.function(everything),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")],
                       outputs=[Arcs.output("moved", "Out", passes_on="xs")]),
        ])
        assert status(net, "Move").held_back == HeldBack(limit="room", arc="moved", place="Out", asked=4, had=2)
        with pytest.raises(NotEnabledError) as refused:
            await NetOperations.fire(net, "Move")
        assert refused.value.why == "no room in place 'Out': it has room for 2 and the firing needs 4"


def keep_all(xs: list[int]) -> list[PassOn[int]]:
    return [PassOn(x) for x in xs]


class TestABadAnswer:
    @pytest.mark.parametrize("answer, error, words", [
        ([1], TypeError, "the binding function 'chosen' of transition 'Take' answered list; it answers a dict of the "
                         "tokens each arc it decides takes, by arc name, or None where nothing can move. The arcs it "
                         "decides: 'xs'"),
        ({}, ValueError, "the binding function 'chosen' of transition 'Take' answered no tokens for input arc 'xs', "
                         "which it decides; it answers the tokens of each arc it decides, an empty list for none"),
        ({"xs": [], "ys": []}, ValueError, "the binding function 'chosen' of transition 'Take' answered tokens for "
                                           "'ys', which is no arc it decides"),
        ({"xs": [9]}, ValueError, "the binding function 'chosen' of transition 'Take' answered for input arc 'xs' a "
                                  "token it was not handed for that arc, or one token twice"),
        (lambda xs: {"xs": [xs[0], xs[0]]}, ValueError, "a token it was not handed for that arc, or one token twice"),
        ({"xs": 3}, TypeError, "the binding function 'chosen' of transition 'Take' answered int for input arc 'xs'; "
                               "it answers a list of the tokens the arc takes"),
    ])
    async def test_it_is_a_failure_a_status_tells_and_a_fire_a_step_and_a_run_raise(self, answer, error, words):
        net = taking(answer)
        told = status(net, "Take")
        assert (told.binding_failed, told.enabling_failed, told.enabling.enabled, told.firable) == (
            True, False, False, False,
        )
        assert TransitionStatuses.of(net, "Take").binding_failed
        for act in (NetOperations.fire(net), NetOperations.step(net), Runner.run(RunContext(net=net))):
            with pytest.raises(error, match=words):
                await act
        assert tokens(net) == {"Stock": [1, 2, 3, 4], "Out": []}, "nothing taken"

    async def test_one_that_raises_is_a_failure_its_own_error_raised(self):
        def broken(xs: list[int]) -> Any:
            raise RuntimeError("the binding function fails")

        net = taking(broken)
        assert status(net, "Take").binding_failed
        with pytest.raises(RuntimeError, match="the binding function fails"):
            await NetOperations.fire(net)

    async def test_a_failure_of_a_guard_after_it_is_the_guard_s(self):
        def broken(xs: list[int]) -> bool:
            raise RuntimeError("the guard fails")

        net = taking(lambda xs: {"xs": xs}, guard=Guards.function(broken))
        told = status(net, "Take")
        assert (told.binding_failed, told.enabling_failed) == (False, True)

    async def test_a_function_that_fails_holds_nothing_back(self):
        net = NetOperations.build([
            Place("Stock", int, [1]), Place("Out", int), Place("Low", int, [1]),
            Transition("Take", keep, inline=True, priority=5.0,
                       binding_function=BindingFunctions.function(answering([1]), name="chosen"),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
            Transition("Lower", keep, inline=True, inputs=[Arcs.take("xs", "Low", list_of=1)],
                       outputs=[Arcs.output("count", "Out")]),
        ])
        listing = TransitionStatuses.of_net(net)
        assert listing["Take"].binding_failed and listing["Lower"].firable and listing["Lower"].outranked_by is None


# --- What it is handed ------------------------------------------------------------------------


class TestWhatItIsHanded:
    async def test_the_arcs_the_engine_picks_the_free_tokens_of_the_arc_it_decides_and_a_parameter(self):
        handed: list[tuple] = []

        def chosen(order: int, items: Candidates[int], most: int) -> dict[str, list[int]]:
            handed.append((order, list(items), most))
            return {"items": list(items)[:most]}

        def pack(order: int, items: list[int]) -> int:
            return order + len(items)

        net = NetOperations.build([
            Place("Orders", int, [7, 8]), Place("Items", int, [1, 2, 3, 4]), Place("Packed", int),
            Transition("Pack", pack, inline=True, binding_function=BindingFunctions.function(chosen),
                       inputs=[Arcs.take("order", "Orders"), Arcs.take("items", "Items", list_of="all")],
                       outputs=[Arcs.output("packed", "Packed")]),
        ], params={"most": 3})
        await NetOperations.fire(net)
        assert handed == [(7, [1, 2, 3, 4], 3)]
        assert tokens(net) == {"Orders": [8], "Items": [4], "Packed": [10]}

    async def test_a_token_an_arc_the_engine_picks_chose_on_its_place_is_no_candidate(self):
        handed: list[list[int]] = []

        def chosen(rest: Candidates[int]) -> dict[str, list[int]]:
            handed.append(list(rest))
            return {"rest": list(rest)}

        def split(first: int, rest: list[int]) -> int:
            return first

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int),
            Transition("Split", split, inline=True, binding_function=BindingFunctions.function(chosen),
                       inputs=[Arcs.take("rest", "Stock", list_of="all"), Arcs.take("first", "Stock")],
                       outputs=[Arcs.output("first", "Out")]),
        ])
        await NetOperations.fire(net)
        assert handed == [[2, 3]]

    async def test_a_token_in_use_is_no_candidate_and_the_function_never_waits_for_it(self):
        handed: list[list[int]] = []

        def chosen(xs: Candidates[int]) -> dict[str, list[int]]:
            handed.append(list(xs))
            return {"xs": list(xs)}

        def look(x: int) -> int:
            return x

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int), Place("Seen", int),
            Transition("Look", look, inline=True, waits_for_launch=True,
                       inputs=[Arcs.read("x", "Stock", filter=Filters.function(lambda x: x == 2, name="second"))],
                       outputs=[Arcs.output("seen", "Seen")]),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(chosen),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        await NetOperations.fire(net, "Look")
        told = status(net, "Take")
        assert told.enabling.enabled and not told.enabling.waiting_for_free_token
        await NetOperations.fire(net, "Take")
        assert handed[-1] == [1, 3]
        assert tokens(net)["Stock"] == [2] and tokens(net)["Out"] == [2]

    async def test_where_only_a_token_in_use_would_meet_its_least_it_is_not_enabled_and_does_not_wait(self):
        def every(xs: Candidates[int]) -> dict[str, list[int]]:
            return {"xs": list(xs)}

        def look(x: int) -> int:
            return x

        net = NetOperations.build([
            Place("Stock", int, [1, 2]), Place("Out", int), Place("Seen", int),
            Transition("Look", look, inline=True, waits_for_launch=True,
                       inputs=[Arcs.read("x", "Stock", filter=Filters.function(lambda x: x == 2, name="second"))],
                       outputs=[Arcs.output("seen", "Seen")]),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(every),
                       inputs=[Arcs.take("xs", "Stock", list_of="all", at_least=2)],
                       outputs=[Arcs.output("count", "Out")]),
        ])
        assert status(net, "Take").enabling.enabled
        await NetOperations.fire(net, "Look")
        told = status(net, "Take")
        assert (told.enabling.enabled, told.enabling.waiting_for_free_token) == (False, False)

    async def test_the_level_of_a_place_as_the_engine_s_picks_leave_it(self):
        handed: list[tuple[Level, Level]] = []

        def chosen(xs: Candidates[int], box: Level, tray: Level) -> dict[str, list[int]]:
            handed.append((xs.level, box))
            return {"xs": list(xs)[:1]}

        def put(first: int, xs: list[int]) -> Results:
            return Results(box=first, tray=xs)

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4, 5], minimum=1, capacity=8), Place("Box", int, [0], capacity=4),
            Place("Tray", int),
            Transition("Put", put, inline=True, binding_function=BindingFunctions.function(chosen),
                       inputs=[Arcs.take("first", "Stock"), Arcs.take("xs", "Stock", list_of="all")],
                       outputs=[Arcs.output("box", "Box", count=2), Arcs.output("tray", "Tray", at_most="any")]),
        ])
        status(net, "Put")
        stock, box = handed[0]
        assert stock == Level(amount=4, out=0, coming=0, minimum=1, capacity=8, available=3, room=4), (
            "the engine's take gone from what is present, its room given back"
        )
        assert box == Level(amount=1, out=0, coming=2, minimum=0, capacity=4, available=1, room=1), (
            "the fixed output arc's most counted as coming"
        )

    async def test_the_level_of_a_place_without_a_capacity_counts_what_firings_took_and_nothing_coming(self):
        handed: list[Level] = []

        def chosen(xs: Candidates[int]) -> dict[str, list[int]]:
            handed.append(xs.level)
            return {"xs": []}

        def hold(x: int) -> int:
            return x

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int),
            Transition("Hold", hold, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", "Stock")],
                       outputs=[Arcs.output("x", "Out")]),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(chosen),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        await NetOperations.fire(net, "Hold")
        status(net, "Take")
        assert handed[-1] == Level(amount=2, out=1, coming=0, minimum=0, capacity=None, available=2, room=None)

    async def test_a_survey_it_reads_is_what_the_engine_s_picks_leave(self):
        handed: list[list[int]] = []

        def chosen(xs: Candidates[int], seen: list[int]) -> dict[str, list[int]]:
            handed.append(seen)
            return {"xs": list(xs)}

        def count(first: int, xs: list[int], seen: list[int]) -> int:
            return len(seen)

        net = NetOperations.build([
            Place("Stock", int, [1, 2]), Place("Shelf", int, [5, 6, 7]), Place("Out", int),
            Transition("Count", count, inline=True, binding_function=BindingFunctions.function(chosen),
                       inputs=[Arcs.take("first", "Shelf"), Arcs.take("xs", "Stock", list_of="all"),
                               Arcs.read("seen", "Shelf", list_of="all")],
                       outputs=[Arcs.output("count", "Out")]),
        ])
        await NetOperations.fire(net)
        assert handed == [[6, 7]] and tokens(net)["Out"] == [2]


class TestNotAskedWhereNoAnswerCouldBeEnough:
    """Where an arc of all it decides has fewer candidates than its ``at least``, no
    answer could be enough: it is not asked, and that choice of the engine's arcs has
    no binding; the search goes on to the engine's next choice."""

    @pytest.mark.counts_calls
    async def test_short_for_every_choice_it_is_never_asked_and_nothing_holds_the_transition_back(self):
        asked: list[str] = []

        def chosen(order: int, items: Candidates[int]) -> dict[str, list[int]]:
            asked.append(f"chosen({order}, {list(items)})")
            return {"items": list(items)}

        def first(order: int) -> bool:
            asked.append(f"first({order})")
            return True

        def pack(order: int, items: list[int]) -> int:
            return order

        net = NetOperations.build([
            Place("Orders", int, [1, 2]), Place("Items", int, [5]), Place("Packed", int),
            Transition("Pack", pack, inline=True, binding_function=BindingFunctions.function(chosen),
                       guard=Guards.function(first),
                       inputs=[Arcs.take("order", "Orders"), Arcs.take("items", "Items", list_of="all", at_least=2)],
                       outputs=[Arcs.output("packed", "Packed")]),
        ])
        told = status(net, "Pack")
        assert (told.enabling.enabled, told.binding_failed, told.held_back) == (False, False, None)
        assert asked == ["first(1)", "first(2)"], "the search goes on to the engine's next choice, asking it nothing"
        with pytest.raises(NotEnabledError, match="no binding"):
            await NetOperations.fire(net, "Pack")
        assert asked == ["first(1)", "first(2)"]

    @pytest.mark.counts_calls
    async def test_it_is_asked_only_of_the_engine_s_choice_that_leaves_it_enough(self):
        asked: list[list[int]] = []

        def chosen(rest: Candidates[int]) -> dict[str, list[int]]:
            asked.append(list(rest))
            return {"rest": list(rest)}

        def split(first: int, rest: list[int]) -> int:
            return first

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int),
            Transition("Split", split, inline=True, binding_function=BindingFunctions.function(chosen),
                       inputs=[Arcs.take("first", "Stock"),
                               Arcs.take("rest", "Stock", list_of="all", at_least=2,
                                         filter=Filters.function(lambda x: x <= 2, name="low"))],
                       outputs=[Arcs.output("first", "Out")]),
        ])
        await NetOperations.fire(net)
        assert asked == [[1, 2]], "first 1 leaves it [2] and first 2 leaves it [1], too few: not asked"
        assert tokens(net) == {"Stock": [], "Out": [3]}


class TestWhatFollowsItsAnswer:
    async def test_the_transition_function_is_handed_the_tokens_oldest_first_whatever_the_order_given(self):
        handed: list[list[int]] = []

        def backwards(xs: list[int]) -> int:
            handed.append(xs)
            return len(xs)

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4]), Place("Out", int),
            Transition("Take", backwards, inline=True,
                       binding_function=BindingFunctions.function(answering(lambda xs: {"xs": [xs[3], xs[1]]}),
                                                                  name="chosen"),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        await NetOperations.fire(net)
        assert handed == [[2, 4]] and tokens(net)["Stock"] == [1, 3]

    async def test_a_guard_part_naming_an_arc_it_decides_is_asked_after_it_of_its_answer(self):
        asked: list[str] = []

        def chosen(order: int, items: Candidates[int]) -> dict[str, list[int]]:
            asked.append(f"chosen({order}, {list(items)})")
            return {"items": list(items)[:order]}

        def enough(items: list[int]) -> bool:
            asked.append(f"enough({items})")
            return len(items) == 2

        def first(order: int) -> bool:
            asked.append(f"first({order})")
            return True

        def pack(order: int, items: list[int]) -> int:
            return order

        net = NetOperations.build([
            Place("Orders", int, [1, 2]), Place("Items", int, [5, 6, 7]), Place("Packed", int),
            Transition("Pack", pack, inline=True, binding_function=BindingFunctions.function(chosen),
                       guard=Guards.all_of(Guards.function(enough), Guards.function(first)),
                       inputs=[Arcs.take("order", "Orders"), Arcs.take("items", "Items", list_of="all")],
                       outputs=[Arcs.output("packed", "Packed")]),
        ])
        await NetOperations.fire(net)
        assert asked == [
            "first(1)", "chosen(1, [5, 6, 7])", "enough([5])", "first(2)", "chosen(2, [5, 6, 7])", "enough([5, 6])",
        ], "the engine's next choice where the guard after the function refuses"
        assert tokens(net) == {"Orders": [1], "Items": [7], "Packed": [2]}

    async def test_an_output_arc_whose_number_follows_an_arc_it_decides_reserves_room_for_what_it_chose(self):
        def two(xs: Candidates[int]) -> dict[str, list[int]]:
            return {"xs": list(xs)[:2]}

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4]), Place("Bin", int, capacity=5),
            Transition("Move", keep_all, inline=True, waits_for_launch=True,
                       binding_function=BindingFunctions.function(two),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")],
                       outputs=[Arcs.output("moved", "Bin", passes_on="xs")]),
        ], record_events=True)
        await NetOperations.fire(net)
        [reserved] = [event for event in net.drain_events() if isinstance(event, Reserved)]
        assert reserved.room_reserved == (("Bin", 2),)
        assert PlaceLimits.holding(net, "Bin").coming == 2

    async def test_an_arc_of_all_it_leaves_to_the_default_takes_what_fits_after_its_answer(self):
        def one(a: Candidates[int]) -> dict[str, list[int]]:
            return {"a": list(a)[:1]}

        def both(a: list[int], b: list[int]) -> Results:
            return Results(out_a=[PassOn(x) for x in a], out_b=[PassOn(x) for x in b])

        net = NetOperations.build([
            Place("A", int, [1, 2]), Place("B", int, [3, 4, 5, 6]), Place("Box", int, capacity=4),
            Transition("Fill", both, inline=True, binding_function=BindingFunctions.function(one),
                       inputs=[Arcs.take("a", "A", list_of="all"), Arcs.take("b", "B", list_of="all")],
                       outputs=[Arcs.output("out_a", "Box", passes_on="a"), Arcs.output("out_b", "Box", passes_on="b")]),
        ], record_events=True)
        await NetOperations.fire(net)
        assert tokens(net) == {"A": [2], "B": [6], "Box": [1, 3, 4, 5]}
        [launched] = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert launched.left_behind == (LeftBehind(arc="b", left=1, place="Box", limit="room"),)

    @pytest.mark.counts_calls
    async def test_its_answer_is_fixed_at_the_reservation_and_a_launch_asks_it_nothing(self):
        asked: list[list[int]] = []

        def two(xs: Candidates[int]) -> dict[str, list[int]]:
            asked.append(list(xs))
            return {"xs": list(xs)[:2]}

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int),
            Transition("Take", keep, inline=True, waits_for_launch=True, binding_function=BindingFunctions.function(two),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        reserved = await NetOperations.fire(net, "Take")
        assert reserved is not None and asked == [[1, 2, 3]]
        assert list(net.place("Stock").tokens) == [3], "taken at the reservation"
        await NetOperations.launch(net, firing=reserved.id)
        assert asked == [[1, 2, 3]] and list(net.place("Out").tokens) == [2]

    async def test_a_priority_function_is_handed_the_binding_with_its_answer(self):
        handed: list[list[int]] = []

        def urgency(xs: list[int]) -> float:
            handed.append(xs)
            return 1.0

        net = taking(lambda xs: {"xs": xs[1:3]}, priority=Priorities.function(urgency))
        assert status(net, "Take").priority == 1.0
        assert handed == [[2, 3]]

    async def test_the_enabling_degree_asks_again_with_what_earlier_firings_take_set_aside(self):
        handed: list[list[int]] = []

        def two(xs: Candidates[int]) -> Optional[dict[str, list[int]]]:
            handed.append(list(xs))
            return {"xs": list(xs)[:2]} if len(xs) >= 2 else None

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4, 5]), Place("Out", int),
            Transition("Take", keep, inline=True, auto_concurrency=3, binding_function=BindingFunctions.function(two),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        assert status(net, "Take").enabling.enabling_degree == 2
        assert handed == [[1, 2, 3, 4, 5], [3, 4, 5], [5]]

    async def test_with_a_binding_function_the_enabling_degree_reckons_the_room_earlier_firings_reserve(self):
        def two(xs: Candidates[int], moved: Level) -> Optional[dict[str, list[int]]]:
            took = min(len(xs), 2, moved.room or 0)
            return {"xs": list(xs)[:took]} if took else None

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3, 4, 5]), Place("Bin", int, capacity=3),
            Transition("Move", keep_all, inline=True, auto_concurrency=3,
                       binding_function=BindingFunctions.function(two),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")],
                       outputs=[Arcs.output("moved", "Bin", passes_on="xs")]),
        ])
        assert status(net, "Move").enabling.enabling_degree == 2, "2, then 1 in the room left"
        maps = NetOperations.maps(net)
        binding, _launchable = EnablingDegrees.oldest(net, net.transitions[0], maps)
        assert binding is not None and [list(item.indices) for item in binding.incoming] == [[0, 1]]
