"""An output arc into a quantitative place may leave its amount to the transition function,
``Arcs.output(name, place, at_least=..., at_most=...)``: room for the most is kept from the firing's
first moment, the function gives the amount by the arc's name, and what it does not use is free as
the firing lands (rules/quantitative-places.md)."""

import datetime
import threading
from typing import Any, Optional

import pytest

from counting_calls import library_calls
from petritype import (
    AmountArc, Arcs, ExecutionMode, Failed, HeldBack, Landed, Launched, Level, Net, NestedNets, NetOperations, PassOn,
    Place, QuantitativePlace, Results, RunContext, Runner, Timings, Transition, TransitionStatuses,
)
from petritype.core.events import FiringAmount

pytestmark = pytest.mark.asyncio


def dissolving(gives: Any, kind: Any = "real", water: Any = 0, most: Any = 2, least: Any = None, take: Any = 1,
               limits: Optional[dict] = None, **declared: Any) -> Net:
    """``Dissolve`` takes gas and dissolves as much as ``gives`` answers, which is what it returns or
    a function to call."""

    def dissolve() -> Any:
        return gives() if callable(gives) else gives

    return NetOperations.build([
        QuantitativePlace("Gas", kind, 5), QuantitativePlace("Water", kind, water, **({"capacity": 3} if limits is None else limits)),
        Transition("Dissolve", dissolve, **{"inline": True, **declared}, inputs=[Arcs.take("gas", "Gas", amount=take)],
                   outputs=[Arcs.output("dissolved", "Water", at_least=least, at_most=most)]),
    ], record_events=True)


def figures(net: Net, place: str) -> tuple:
    level = NestedNets.level(net, place)
    return level.amount, level.out, level.coming


async def outcome(net: Net, name: str = "Dissolve") -> Any:
    firing = await NetOperations.fire(net, name)
    assert firing is not None and firing.outcome is not None
    return firing.outcome


# --- what it gives ---


@pytest.mark.parametrize("kind, gives, lands", [
    ("real", Results(dissolved=2.0), 2.0), ("real", Results(dissolved=0.5), 0.5), ("real", Results(dissolved=1), 1.0),
    ("real", Results(dissolved=0.0), 0.0), ("real", Results(dissolved=None), 0.0), ("real", Results(), 0.0),
    ("real", None, 0.0), ("real", Results(dissolved=-0.0), 0.0),
    ("whole", Results(dissolved=2), 2), ("whole", Results(dissolved=1), 1), ("whole", Results(dissolved=0), 0),
    ("whole", None, 0),
])
async def test_all_part_or_none_of_the_most_lands_and_the_rest_is_free(kind, gives, lands):
    net = dissolving(gives, kind, waits_for_launch=True)
    await NetOperations.fire(net, "Dissolve")
    assert figures(net, "Water") == (0, 0, 2) and NestedNets.level(net, "Water").room == 1
    await NetOperations.launch(net, "Dissolve")
    assert figures(net, "Water") == (lands, 0, 0) and NestedNets.level(net, "Water").room == 3 - lands
    amount = NestedNets.level(net, "Water").amount
    told = net.drain_events()[-1].amounts[1].amount
    for number in (amount, told):
        assert type(number) is (float if kind == "real" else int) and number == lands and str(number)[0] != "-"
    assert figures(net, "Gas") == (4, 0, 0)


async def test_the_room_kept_while_it_runs_holds_another_put_back():
    started, held = threading.Event(), threading.Event()

    def slow() -> Results:
        started.set()
        held.wait(30)
        return Results(dissolved=0.5)

    net = NetOperations.build([
        QuantitativePlace("Water", "real", capacity=3),
        Transition("Dissolve", slow, outputs=[Arcs.output("dissolved", "Water", at_most=2.0)]),
        Transition("Top up", None, outputs=[Arcs.output("water", "Water", amount=1.5)]),
    ])
    try:
        firing = await NetOperations.fire(net, "Dissolve")
        assert firing is not None and TransitionStatuses.of(net, "Top up").held_back == HeldBack(
            limit="room", arc="water", place="Water", asked=1.5, had=1.0,
        )
    finally:
        held.set()
    await NetOperations.wait(net, [firing])
    assert figures(net, "Water") == (0.5, 0, 0) and TransitionStatuses.of(net, "Top up").enabling.enabled


async def test_it_is_enabled_only_while_there_is_room_for_the_most():
    net = dissolving(Results(dissolved=0.0), water=1.5)
    assert TransitionStatuses.of(net, "Dissolve").held_back == HeldBack(
        limit="room", arc="dissolved", place="Water", asked=2.0, had=1.5,
    )
    roomy = dissolving(Results(dissolved=0.0), limits={"capacity": 9}, auto_concurrency=9)
    assert TransitionStatuses.of(roomy, "Dissolve").enabling.enabling_degree == 4, "each firing ahead keeps the most"


async def test_a_change_of_the_room_is_seen_by_what_was_kept():
    net = NetOperations.build([
        QuantitativePlace("Water", "real", 2.0, capacity=3),
        Transition("Dissolve", lambda: None, inline=True, outputs=[Arcs.output("dissolved", "Water", at_most=2.0)]),
    ], exposed=True)
    assert not TransitionStatuses.of(net, "Dissolve").enabling.enabled
    NestedNets.remove_amount(net, "Water", 1.0)
    assert TransitionStatuses.of(net, "Dissolve").enabling.enabled


async def test_with_a_take_at_the_same_place_the_larger_of_the_two_is_held():
    def turn(old: AmountArc[float]) -> Results:
        seen.append(old)
        return Results(new=0.5)

    seen: list = []
    for take, coming in ((0.5, 1.5), (2.0, 0.0), (2.5, 0.0)):
        net = NetOperations.build([
            QuantitativePlace("Tank", "real", 3.0, capacity=3),
            Transition("Turn", turn, inline=True, waits_for_launch=True, inputs=[Arcs.take("old", "Tank", amount=take)],
                       outputs=[Arcs.output("new", "Tank", at_most=2.0)]),
        ])
        assert TransitionStatuses.of(net, "Turn").enabling.enabled == (take >= 2.0)
        if take < 2.0:
            net = NetOperations.build([
                QuantitativePlace("Tank", "real", 1.5, capacity=3), *net.transitions,
            ])
        before = NestedNets.level(net, "Tank").amount
        await NetOperations.fire(net, "Turn")
        assert figures(net, "Tank") == (before - take, take, coming)
        assert seen == [], "the function has not run"
        await NetOperations.launch(net, "Turn")
        assert figures(net, "Tank") == (before - take + 0.5, 0, 0)
        assert seen.pop() == AmountArc[float](arc_amount=take, level=Level[float](
            amount=before - take, coming=coming, capacity=3.0,
        )), "the level counts the most, beyond what is taken, in what is coming"


async def test_beside_tokens_an_amount_goes_by_name_and_the_tokens_by_name_too_or_by_type():
    def by_name(paper: str) -> Results:
        return Results(ink=0.25, page=PassOn(paper))

    def by_type(paper: str) -> str:
        return paper + "!"

    for function, passes_on, ink, page in ((by_name, "paper", 0.25, "A4"), (by_type, None, 0.0, "A4!")):
        net = NetOperations.build([
            Place("Papers", str, ["A4"]), Place("Pages", str), QuantitativePlace("Ink", "real"),
            Transition("Print", function, inline=True, inputs=[Arcs.take("paper", "Papers")],
                       outputs=[Arcs.output("ink", "Ink", at_most=1.0), Arcs.output("page", "Pages", passes_on=passes_on)]),
        ])
        done = await outcome(net, "Print")
        assert done.landed and [token.arc for token in done.produced] == ["page"]
        assert net.place("Pages").tokens == [page] and figures(net, "Ink")[0] == ink


async def test_a_run_gives_what_the_room_allows():
    def half(gas: AmountArc[float]) -> Results:
        return Results(water=gas.arc_amount / 2, air=gas.arc_amount / 2)

    for mode in ExecutionMode:
        net = NetOperations.build([
            QuantitativePlace("Gas", "real", 5.0), QuantitativePlace("Water", "real", capacity=2.0), QuantitativePlace("Air", "real"),
            Transition("Split", half, inputs=[Arcs.take("gas", "Gas", amount=1.0)],
                       outputs=[Arcs.output("water", "Water", at_most=1.0), Arcs.output("air", "Air", at_most="any")]),
        ])
        summary = await Runner.run(RunContext(net=net, mode=mode))
        assert summary.counts.landed == 3 and [figures(net, name)[0] for name in ("Gas", "Water", "Air")] == [2.0, 1.5, 1.5]


# --- what is told ---


async def test_an_observer_is_told_the_most_and_then_what_landed():
    net = dissolving(Results(dissolved=0.5))
    await NetOperations.fire(net, "Dissolve")
    launched, landed = net.drain_events()
    assert isinstance(launched, Launched) and isinstance(landed, Landed) and landed.produced == ()
    assert launched.amounts == (
        FiringAmount("gas", "Gas", "take", 1.0, Level[float](amount=4.0, out=1.0)),
        FiringAmount("dissolved", "Water", "put", 2.0, Level[float](amount=0.0, coming=2.0, capacity=3.0)),
    )
    assert landed.amounts == (
        FiringAmount("gas", "Gas", "take", 1.0, Level[float](amount=4.0)),
        FiringAmount("dissolved", "Water", "put", 0.5, Level[float](amount=0.5, capacity=3.0)),
    )


async def test_of_a_most_of_any_nothing_is_told_until_it_lands():
    net = dissolving(Results(dissolved=2.5), most="any", limits={})
    await NetOperations.fire(net, "Dissolve")
    launched, landed = net.drain_events()
    assert [each.arc for each in launched.amounts] == ["gas"]
    assert landed.amounts[1] == FiringAmount("dissolved", "Water", "put", 2.5, Level[float](amount=2.5))


# --- what is wrong ---


DISSOLVED = "transition 'Dissolve': output arc 'dissolved' to place 'Water' declares"
WRONG = [
    ("real", None, 2.5, "0.0..2.0", "2.5", "to let it put more, declare a higher at_most (Arcs.output)"),
    ("real", None, 2.000001, "0.0..2.0", "2.000001", "to let it put more, declare a higher at_most (Arcs.output)"),
    ("real", 0.5, 0.25, "0.5..2.0", "0.25", "to let it put less, declare a lower at_least, 0 for nothing (Arcs.output)"),
    ("real", 0.5, None, "0.5..2.0", "nothing", "to let it put less, declare a lower at_least, 0 for nothing (Arcs.output)"),
    ("real", None, -0.5, "0.0..2.0", "-0.5", "an arc puts 0 or more"),
    ("real", None, "1.0", "0.0..2.0", "'1.0'", "the amount is a str, not a real number"),
    ("real", None, [1.0], "0.0..2.0", "[1.0]", "the amount is a list, not a real number"),
    ("real", None, True, "0.0..2.0", "True", "the amount is a bool, not a real number"),
    ("real", None, float("nan"), "0.0..2.0", "nan", "the amount is nan: a real number is finite"),
    ("real", None, float("inf"), "0.0..2.0", "inf", "the amount is inf: a real number is finite"),
    ("whole", None, 3, "0..2", "3", "to let it put more, declare a higher at_most (Arcs.output)"),
    ("whole", 1, 0, "1..2", "0", "to let it put less, declare a lower at_least, 0 for nothing (Arcs.output)"),
    ("whole", None, 1.0, "0..2", "1.0", "the amount is 1.0, a float, not a whole number, which is an int"),
    ("whole", None, 2**63, "0..2", "9223372036854775808",
     "the amount is 9223372036854775808, past the range of a whole number, 64 bits signed"),
]


@pytest.mark.parametrize("kind, least, gives, declares, gave, why", WRONG)
async def test_a_wrong_amount_fails_the_firing_whatever_tries_remain(kind, least, gives, declares, gave, why):
    net = dissolving(Results(dissolved=gives), kind, least=least, tries=3)
    done = await outcome(net)
    assert not done.landed and done.kind == "result" and isinstance(done.error.__cause__, ValueError)
    assert str(done.error.__cause__) == f"{DISSOLVED} {declares} for each firing, and this firing gave {gave} along it: {why}"
    assert figures(net, "Water") == (0, 0, 0) and figures(net, "Gas") == (5, 0, 0)
    assert NetOperations.firings_between_tries(net) == ()
    _launched, failed = net.drain_events()
    assert isinstance(failed, Failed) and [each.amount for each in failed.amounts] == [1, 2], "the most, whose room is free"


async def test_every_wrong_amount_is_told_at_once_and_no_token_lands():
    net = NetOperations.build([
        QuantitativePlace("Water", "whole"), QuantitativePlace("Air", "whole"), Place("Slips", str),
        Transition("Split", lambda: Results(slip="done", water=3, air=-1), inline=True, outputs=[
            Arcs.output("water", "Water", at_most=2), Arcs.output("slip", "Slips"), Arcs.output("air", "Air", at_most=2),
        ]),
    ])
    done = await outcome(net, "Split")
    assert str(done.error.__cause__) == (
        "transition 'Split': output arc 'water' to place 'Water' declares 0..2 for each firing, and this firing gave 3 along "
        "it: to let it put more, declare a higher at_most (Arcs.output); also, output arc 'air' to place 'Air' declares 0..2 "
        "for each firing, and this firing gave -1 along it: an arc puts 0 or more"
    )
    assert net.place("Slips").tokens == []


async def test_a_wrong_token_beside_a_right_amount_leaves_both_places_as_they_were():
    net = NetOperations.build([
        QuantitativePlace("Water", "whole", 1), Place("Slips", str),
        Transition("Split", lambda: Results(slip=7, water=2), inline=True, outputs=[
            Arcs.output("water", "Water", at_most=2), Arcs.output("slip", "Slips"),
        ]),
    ], record_events=True)
    done = await outcome(net, "Split")
    assert not done.landed and figures(net, "Water") == (1, 0, 0) and net.place("Slips").tokens == []
    assert net.drain_events()[-1].amounts[0].amount == 2


async def test_an_amount_is_given_by_name_and_never_by_type():
    done = await outcome(dissolving(1.5))
    assert str(done.error.__cause__) == (
        "the transition function of transition 'Dissolve' returned float, and its output arcs put amounts, which it gives by "
        "the arc's name: return Results(dissolved=...)"
    )
    net = NetOperations.build([
        QuantitativePlace("Water", "real"), Place("Slips", str),
        Transition("Split", lambda: 1.5, inline=True, outputs=[
            Arcs.output("water", "Water", at_most=2.0), Arcs.output("slip", "Slips", at_least=0, at_most=1),
        ]),
    ])
    done = await outcome(net, "Split")
    assert str(done.error.__cause__) == (
        "No output place of transition \"Split\" matches its result of type <class 'float'>. The amount along output arc "
        "'water' is given by its name: Results(water=...)."
    )


async def test_a_none_that_is_a_token_beside_it_is_judged_as_ever():
    def forgets() -> str:
        return None  # type: ignore[return-value]

    net = NetOperations.build([
        QuantitativePlace("Water", "real"), Place("Slips", Optional[str]),
        Transition("Split", forgets, inline=True, outputs=[
            Arcs.output("water", "Water", at_most=2.0), Arcs.output("slip", "Slips"),
        ]),
    ])
    done = await outcome(net, "Split")
    assert "returned None against its own return annotation, str, which does not admit None" in str(done.error.__cause__)


async def test_an_arc_that_fixes_its_amount_is_given_none_beside_one_that_does_not():
    net = NetOperations.build([
        QuantitativePlace("Water", "whole"), QuantitativePlace("Air", "whole"),
        Transition("Split", lambda: Results(water=1, air=1), inline=True, outputs=[
            Arcs.output("water", "Water", at_most=2), Arcs.output("air", "Air", amount=1),
        ]),
    ])
    done = await outcome(net, "Split")
    assert str(done.error.__cause__) == (
        "the result of transition 'Split' names output arc 'air', which puts the fixed amount 1 at place 'Air': the "
        "transition function gives no result along it"
    )


# --- with a tolerance ---


@pytest.mark.parametrize("least, gives, lands", [
    (None, 2.05, 2.05), (None, 2.15, None), (0.5, 0.45, 0.45), (0.5, 0.35, None),
    # An amount no more than the difference allowed is compared exactly, and lands at no limit.
    (0.15, 0.1, None), (0.15, 0.0, None), (0.15, 0.11, 0.11), (None, 0.05, 0.05), (0.05, 0.05, 0.05), (0.05, 0.01, None),
])
async def test_with_a_tolerance_an_amount_is_judged_as_every_other_there(least, gives, lands):
    net = dissolving(Results(dissolved=gives), least=least, limits={"capacity": 3, "absolute_tolerance": 0.1})
    done = await outcome(net)
    assert done.landed == (lands is not None)
    assert figures(net, "Water") == (lands or 0.0, 0, 0)


async def test_what_lands_within_the_tolerance_of_the_capacity_lands_at_it():
    net = dissolving(Results(dissolved=2.05), water=1.0, limits={"capacity": 3, "absolute_tolerance": 0.1})
    assert (await outcome(net)).landed and figures(net, "Water") == (3.0, 0, 0)


# --- a most of any ---


async def test_with_any_for_its_most_no_room_is_kept_and_the_range_bounds_it():
    top = 2**63 - 1
    net = dissolving(lambda: Results(dissolved=given.pop()), "whole", water=top - 10, most="any", limits={}, waits_for_launch=True,
                     auto_concurrency=9)
    given = [10]
    await NetOperations.fire(net, "Dissolve")
    assert figures(net, "Water") == (top - 10, 0, 0)
    await NetOperations.launch(net, "Dissolve")
    assert figures(net, "Water") == (top, 0, 0)
    assert TransitionStatuses.of(net, "Dissolve").enabling.enabled, "a firing may give nothing"
    given = [1]
    await NetOperations.fire(net, "Dissolve")
    firing = await NetOperations.launch(net, "Dissolve")
    assert firing.outcome is not None and str(firing.outcome.error.__cause__) == (
        f"{DISSOLVED} 0..any for each firing, and this firing gave 1 along it: place 'Water' may hold at most {top}, the end "
        f"of the range of a whole number, and has room for 0"
    )


async def test_with_any_for_its_most_what_is_within_rounding_of_the_end_of_the_range_lands_at_it():
    largest = 1.7976931348623157e308
    for gives in (1.1e300, 1.3e300):  # 1e300 is free, and 1.8e299 allowed
        net = dissolving(Results(dissolved=gives), water=largest - 1e300, most="any", limits={})
        lands = gives < 1.2e300
        assert (await outcome(net)).landed == lands
        assert figures(net, "Water") == (largest if lands else largest - 1e300, 0, 0)
    net = dissolving(Results(dissolved=1e298), water=largest, most="any", limits={})
    assert not (await outcome(net)).landed, "no larger than what is allowed, and so compared exactly"


async def test_with_any_for_its_most_what_others_hold_and_its_own_take_are_counted():
    top = 2**63 - 1

    def pump(turn: AmountArc) -> Results:
        return Results(back=given.pop())

    for value, lands in ((7, True), (8, False)):
        given = [value]
        net = NetOperations.build([
            QuantitativePlace("Tank", "whole", top - 5),
            Transition("Turn", pump, inline=True, waits_for_launch=True, inputs=[Arcs.take("turn", "Tank", amount=4)],
                       outputs=[Arcs.output("back", "Tank", at_most="any")]),
            Transition("Fill", None, waits_for_launch=True, auto_concurrency=2, outputs=[Arcs.output("fill", "Tank", amount=1)]),
        ])
        for name in ("Fill", "Turn", "Fill"):
            await NetOperations.fire(net, name)
        firing = await NetOperations.launch(net, "Turn")
        assert firing.outcome is not None and firing.outcome.landed == lands
        assert figures(net, "Tank") == ((top - 5 - 4 + 7 if lands else top - 5), 0, 0)


async def test_with_any_for_its_most_a_take_made_before_a_set_is_no_room():
    top = 2**63 - 1
    net = NetOperations.build([
        QuantitativePlace("Tank", "whole", 9),
        Transition("Turn", lambda: Results(back=5), inline=True, waits_for_launch=True,
                   inputs=[Arcs.take("turn", "Tank", amount=4)], outputs=[Arcs.output("back", "Tank", at_most="any")]),
    ], exposed=True)
    await NetOperations.fire(net, "Turn")
    NestedNets.set_amount(net, "Tank", top - 4)
    firing = await NetOperations.launch(net, "Turn")
    assert firing.outcome is not None and "and has room for 4" in str(firing.outcome.error.__cause__)


# --- failures and tries ---


async def test_a_failure_gives_the_room_back():
    def fails() -> None:
        raise RuntimeError("the pump is blocked")

    net = dissolving(fails)
    assert not (await outcome(net)).landed
    assert figures(net, "Water") == (0, 0, 0) and NestedNets.level(net, "Water").room == 3.0


async def test_the_room_is_kept_through_every_try_and_the_last_one_s_amount_lands():
    tried = []

    def second() -> Results:
        tried.append(True)
        if len(tried) == 1:
            raise RuntimeError("the pump is blocked")
        return Results(dissolved=0.75)

    net = dissolving(second, tries=2, wait_between_tries=Timings.after(datetime.timedelta(0)), waits_for_launch=True)
    await NetOperations.fire(net, "Dissolve")
    firing = await NetOperations.launch(net, "Dissolve")
    assert len(tried) == 2 and firing.outcome is not None and firing.outcome.landed and figures(net, "Water") == (0.75, 0, 0)


async def test_every_try_keeps_the_room_while_the_place_changes():
    def always() -> Results:
        raise RuntimeError("the pump is blocked")

    net = dissolving(always, tries=2, wait_between_tries=Timings.after(datetime.timedelta(hours=1)))
    firing = await NetOperations.fire(net, "Dissolve")
    assert firing is not None and firing.between_tries and figures(net, "Water") == (0, 0, 2.0)


async def test_what_it_would_have_given_is_told_after_a_refusal_it_met():
    """A firing whose function met a refusal fails for it, and a wrong amount is told after."""

    def meddles() -> Results:
        try:
            NestedNets.set_amount(net, "Water", 1.0)
        except Exception:
            pass
        return Results(dissolved=9.0)

    net = dissolving(meddles)
    done = await outcome(net)
    assert not done.landed and done.error.later is not None and "this firing gave 9.0 along it" in str(done.error.later.error)


# --- what it costs ---


@pytest.mark.counts_calls
async def test_a_firing_that_gives_an_amount_among_many_nets_makes_the_calls_it_makes_among_few():
    async def calls(size: int) -> int:
        net = NetOperations.build([Place("Vats", Net, [
            dissolving(Results(dissolved=0.0), limits={"capacity": 3, "port": True}) for _ in range(size)
        ], nested=True, stepping="passive")], exposed=True)
        inner = net.place("Vats").tokens[size // 2]
        await NetOperations.fire(inner, "Dissolve")
        with library_calls() as count:
            await NetOperations.fire(inner, "Dissolve")
        return count.calls

    assert await calls(3) == await calls(300)
