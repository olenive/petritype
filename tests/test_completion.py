"""Completion criteria and the key ``completed`` (``rules/nets-inside-nets.md`` 25): the tests that
Python and Rust write under the same names. The net is the van and its depot (``delivery_van``)."""

import asyncio
import copy
import itertools
import json
import pickle
from typing import Any, Iterator, Optional

import pytest

from petritype import (
    Arcs, Clock, CompletionCriterion, ExecutionMode, Filters, Guards, Key, NestedNets, Net, NetJson, NetOperations, NotEnabledError,
    Parameter, PassOn, Place, Port, QuantitativePlace, Reach, Results, RunContext, Runner, SubnetPlace, Templates, Transition,
    TransitionStatuses, petri_net,
)
from petritype.core.net_components import NetParams
from petritype.plotting.rustworkx_graph import RustworkxGraph
from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
from delivery_van import COMPLETED, CRITERIA, LOST, NINE, WAYS, Held, Parcel, Vans, deliver
from scrapped_cars import Counted, Yard, external
from tests.test_runner_owner import Harness, result

completed = NetOperations.completed
UNDER_WAY = pytest.mark.parametrize("way", WAYS)
MODES = pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=lambda mode: mode.name.lower())
BROKEN = ValueError("the label cannot be read")


@pytest.mark.asyncio
async def test_a_net_is_completed_while_all_its_criteria_are_met():
    van = Vans.van(to_deliver=1, delivered=3)
    depot = Vans.depot(van)
    assert completed(van) is False and Vans.keys(depot) == [False]
    await NetOperations.fire(van, "Deliver", wait=True)
    assert completed(van) is True and Vans.keys(depot) == [True]
    for to_deliver, delivered in ((0, 3), (1, 4)):
        assert completed(Vans.van(to_deliver, delivered)) is False, "one criterion is met and the other is not"


def test_a_net_that_declares_no_criteria_says_so():
    van = Vans.van(delivered=4, criteria=())
    assert completed(van) is None
    assert van.completion_criteria == () and Vans.van().completion_criteria == CRITERIA


@pytest.mark.asyncio
async def test_completion_does_not_last():
    van = Vans.van(delivered=4)
    depot = Vans.depot(van)
    assert completed(van) is True
    NestedNets.put(van, "To deliver", [Parcel()])
    assert completed(van) is False and Vans.keys(depot) == [False]
    await NetOperations.fire(van, "Deliver", wait=True)
    assert completed(van) is True and Vans.keys(depot) == [True]


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["To deliver", "Delivered"])
async def test_a_token_that_a_firing_took_counts_for_at_most_and_not_for_at_least(way: str, source: str):
    held = Held(way)
    van = Vans.van(1 if source == "To deliver" else 0, 4, 0, Place("Truck", Parcel), Vans.job(
        "Unload", held, [Arcs.take("parcel", source)], [Arcs.output("truck", "Truck")],
    ))
    depot = Vans.depot(van)
    assert completed(van) is (source == "Delivered")
    firing = await held.begin(van, "Unload")
    try:
        assert completed(van) is False and Vans.keys(depot) == [False]
    finally:
        await held.end(van, firing, depot)
    assert completed(van) is (source == "To deliver")


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("filter", [None, Filters.equal("mark", "")], ids=["no filter", "a filter"])
async def test_a_criterion_with_both_limits_counts_a_token_taken_for_one_of_them(way: str, filter: Any):
    held = Held(way)
    van = Vans.van(0, 4, 0, Place("Truck", Parcel), Vans.job(
        "Unload", held, [Arcs.take("parcel", "Delivered")], [Arcs.output("truck", "Truck")],
    ), criteria=(CompletionCriterion("Delivered", at_least=4, at_most=9, filter=filter),))
    depot = Vans.depot(van)
    assert completed(van) is True
    firing = await held.begin(van, "Unload")
    try:
        assert completed(van) is False
    finally:
        await held.end(van, firing, depot)


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["Returned", "Delivered"])
@pytest.mark.parametrize("capacity", [None, 9], ids=["no capacity", "a capacity"])
async def test_a_token_that_is_coming_counts_for_at_most_and_not_for_at_least(way: str, target: str, capacity: Any):
    held = Held(way, Parcel())
    goal = CompletionCriterion("Bin", at_most=0) if target == "Returned" else CompletionCriterion("Bin", at_least=4)
    van = Vans.van(
        0, 4, 0, Place("Bin", Parcel, [Parcel()] * (0 if target == "Returned" else 3), capacity=capacity), Place("Orders", int, [1]),
        Vans.job("Collect", held, [Arcs.take("parcel", "Orders")], [Arcs.output("bin", "Bin")]),
        criteria=(*CRITERIA, goal),
    )
    depot = Vans.depot(van)
    assert completed(van) is (target == "Returned")
    firing = await held.begin(van, "Collect")
    try:
        assert completed(van) is False and Vans.keys(depot) == [False]
    finally:
        await held.end(van, firing, depot)
    assert completed(van) is (target == "Delivered")


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize(("arc", "during"), [
    ({"at_least": 0, "at_most": "any"}, False), ({"at_least": 0, "at_most": 2}, True), ({"at_least": 0, "at_most": 3}, False),
    ({"count": Arcs.as_many_as("parcel")}, True),
], ids=["any number", "no more than allowed", "more than allowed", "as many as were taken"])
async def test_what_is_coming_is_the_most_that_a_firing_may_put(way: str, arc: dict, during: bool):
    """Two of the most that ``Returned`` may hold are there; a firing that takes one of them gives the
    room of its own token back."""
    held = Held(way, [Parcel()])
    van = Vans.van(0, 0, 1, Vans.job(
        "Sort", held, [Arcs.take("parcel", "Returned")], [Arcs.output("returned", "Returned", **arc)],
    ), criteria=(CompletionCriterion("Returned", at_most=2),))
    depot = Vans.depot(van)
    firing = await held.begin(van, "Sort")
    try:
        assert completed(van) is during
    finally:
        await held.end(van, firing, depot)
    assert completed(van) is True


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize(("orders", "during"), [(2, True), (3, False)])
async def test_a_batch_firing_brings_what_each_of_its_times_may_put(way: str, orders: int, during: bool):
    """The numbers that an output arc of a batch transition declares are for one time."""
    held = Held(way, [Parcel()] * (2 * orders))

    def collect(orders: list[int]) -> list[Parcel]:
        return held(orders)

    van = Vans.van(0, 0, 0, Place("Orders", int, [*range(orders)]), Transition(
        "Collect", collect, batch=True, inputs=[Arcs.take("orders", "Orders", list_of=1)],
        outputs=[Arcs.output("returned", "Returned", count=2)], **held.declares,
    ), criteria=(CompletionCriterion("Returned", at_most=5),))
    depot = Vans.depot(van)
    assert completed(van) is True
    firing = await held.begin(van, "Collect")
    try:
        assert completed(van) is during and Vans.keys(depot) == [during]
    finally:
        await held.end(van, firing, depot)
    assert completed(van) is during


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("filter", [None, Filters.equal("mark", "lost")], ids=["no filter", "a filter"])
@pytest.mark.parametrize(("reach", "during"), [
    (Arcs.reach("Returned"), False), (Arcs.reach("Returned", at_least=0, at_most=1), False), (Arcs.reach("Returned", removes_at_most=1), True),
    (Arcs.reach("Delivered", at_least=0, at_most=1), True),
], ids=["any number", "one", "a removal alone", "another place"])
async def test_what_a_firing_around_may_put_into_the_net_it_took_is_coming(way: str, reach: Reach, during: bool, filter: Any):
    held = Held(way, 1)
    van = Vans.van(0, 4, criteria=(*CRITERIA, CompletionCriterion("Returned", at_most=0, filter=filter)))
    depot = Vans.depot(van, more=[Transition(
        "Load", held, inputs=[Arcs.take("parcel", "Vans", reaches=[reach])], outputs=[Arcs.output("parked", "Parked")], **held.declares,
    )])
    assert completed(van) is True
    firing = await held.begin(depot, "Load")
    try:
        assert completed(van) is during
    finally:
        await held.end(depot, firing, depot)
    assert completed(van) is True, "nothing was put"


def sorting_depot(held: Held, van: Net) -> Net:
    """A depot whose ``Sort`` takes a van, removes a parcel from its ``Returned`` and may put one there. It puts none."""
    def sort(van: Net) -> int:
        held(van)
        NestedNets.take(van, "Returned")
        return 1

    return Vans.depot(van, more=[Transition(
        "Sort", sort, inputs=[Arcs.take("van", "Vans", reaches=[Arcs.reach("Returned", at_least=0, at_most=1, removes=1)])],
        outputs=[Arcs.output("parked", "Parked")], **held.declares,
    )])


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize(("most", "filter", "during"), [(1, None, True), (1, LOST, True), (0, LOST, False)])
async def test_what_a_firing_around_must_remove_makes_up_for_what_it_may_put_but_for_a_filter(
    way: str, most: int, filter: Any, during: bool,
):
    """There is no more after ``Sort`` than there was. For a filter, ``Sort`` may exchange a parcel that is not lost for
    one that is."""
    held = Held(way)
    van = Vans.van(0, 0, [Parcel(mark="refused")], criteria=(CompletionCriterion("Returned", at_most=most, filter=filter),))
    depot = sorting_depot(held, van)
    assert completed(van) is True
    firing = await held.begin(depot, "Sort")
    try:
        assert completed(van) is during
    finally:
        await held.end(depot, firing, depot)
    assert completed(van) is True


@UNDER_WAY
@pytest.mark.asyncio
async def test_a_token_that_a_firing_only_reads_is_present(way: str):
    held = Held(way, 1)
    van = Vans.van(0, 4, 0, Place("Log", int), Vans.job(
        "Check", held, [Arcs.read("parcel", "Delivered")], [Arcs.output("log", "Log")],
    ))
    depot = Vans.depot(van)
    firing = await held.begin(van, "Check")
    try:
        assert completed(van) is True and Vans.keys(depot) == [True]
    finally:
        await held.end(van, firing, depot)


def test_an_enabled_transition_changes_no_count():
    van = Vans.van(0, 4, 0, Place("Truck", Parcel), Transition(
        "Unload", deliver, inline=True, inputs=[Arcs.take("parcel", "Delivered")], outputs=[Arcs.output("truck", "Truck")],
    ))
    depot = Vans.depot(van)
    assert TransitionStatuses.of(van, "Unload").enabling.enabled
    assert completed(van) is True and Vans.keys(depot) == [True]


NONE_LOST = CompletionCriterion("Returned", at_most=0, filter=LOST)


@pytest.mark.parametrize("filter", [
    LOST, Filters.function(lambda parcel: parcel.mark == "lost", name="is lost"), Filters.equal("mark", Parameter("sought")),
], ids=["a standard filter", "a designer's", "a net parameter"])
def test_a_criterion_with_a_filter_counts_only_the_tokens_it_accepts(filter: Any):
    criteria = (*CRITERIA, CompletionCriterion("Returned", at_most=0, filter=filter))
    van = Vans.van(0, 4, [Parcel(mark="refused")], criteria=criteria, params={"sought": "lost"})
    assert completed(van) is True
    NestedNets.put(van, "Returned", [Parcel(mark="lost")])
    assert completed(van) is False


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("mark", ["refused", "lost"])
async def test_a_coming_token_counts_as_if_the_filter_accepted_it(way: str, mark: str):
    held = Held(way, Parcel(mark=mark))
    van = Vans.van(0, 4, 0, Place("Orders", int, [1]), Vans.job(
        "Collect", held, [Arcs.take("parcel", "Orders")], [Arcs.output("returned", "Returned")],
    ), criteria=(*CRITERIA, NONE_LOST))
    depot = Vans.depot(van)
    firing = await held.begin(van, "Collect")
    try:
        assert completed(van) is False
    finally:
        await held.end(van, firing, depot)
    assert completed(van) is (mark == "refused")


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("mark", ["refused", "lost"])
async def test_a_token_that_a_firing_took_is_shown_to_the_filter(way: str, mark: str):
    held = Held(way)
    van = Vans.van(0, 4, [Parcel(mark=mark)], Place("Shelf", Parcel), Vans.job(
        "Store", held, [Arcs.take("parcel", "Returned")], [Arcs.output("shelf", "Shelf")],
    ), criteria=(*CRITERIA, NONE_LOST))
    depot = Vans.depot(van)
    firing = await held.begin(van, "Store")
    try:
        assert completed(van) is (mark == "refused")
    finally:
        await held.end(van, firing, depot)
    assert completed(van) is True


class PassesOn(Held):
    """``Held``, whose function passes on what it was handed."""

    def __call__(self, parcel: Any) -> PassOn[Any]:
        return PassOn(super().__call__(parcel))


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("mark", ["refused", "lost"])
@pytest.mark.parametrize(("held", "arc", "during"), [
    (Held, {}, False), (PassesOn, {"passes_on": "parcel"}, True), (PassesOn, {"passes_on": "parcel", "at_least": 0}, True),
], ids=["exchanged", "passed on", "passed on or not"])
async def test_a_parcel_that_a_firing_may_exchange_counts_as_if_the_filter_accepted_it(
    way: str, held: type[Held], arc: dict, during: bool, mark: str,
):
    """``Sort`` takes a parcel from ``Returned`` and puts one back, which may be another and lost. One that
    it passes on is the parcel it took, whose mark the filter reads."""
    sorts = held(way)
    van = Vans.van(0, 4, [Parcel(mark=mark)], Vans.job(
        "Sort", sorts, [Arcs.take("parcel", "Returned")], [Arcs.output("returned", "Returned", **arc)],
    ), criteria=(*CRITERIA, NONE_LOST))
    depot = Vans.depot(van)
    assert completed(van) is (mark == "refused")
    firing = await sorts.begin(van, "Sort")
    try:
        assert completed(van) is (during and mark == "refused")
        assert Vans.keys(depot) == [during and mark == "refused"]
    finally:
        await sorts.end(van, firing, depot)
    assert completed(van) is (mark == "refused")


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize(("marks", "most", "during"), [
    (("lost", "refused"), 1, False), (("lost", "refused"), 2, True), (("refused", "refused"), 1, True), (("refused", "refused"), 0, False),
    (("lost", "lost"), 2, True), (("lost", "lost"), 1, False),
])
async def test_a_firing_that_passes_one_parcel_on_and_exchanges_another_counts_the_most_that_may_be_accepted(
    way: str, marks: tuple[str, str], most: int, during: bool,
):
    """``Sort`` passes ``first`` on, and puts one parcel back that may be another than ``second``."""
    held = Held(way, Results(first=None))

    def sort(first: Parcel, second: Parcel) -> Results:
        held(first)
        return Results(first=PassOn(first), second=second)

    van = Vans.van(0, 0, [Parcel(mark=mark) for mark in marks], Transition(
        "Sort", sort, inputs=[Arcs.take("first", "Returned"), Arcs.take("second", "Returned")],
        outputs=[Arcs.output("first", "Returned", passes_on="first"), Arcs.output("second", "Returned")], **held.declares,
    ), criteria=(CompletionCriterion("Returned", at_most=most, filter=LOST),))
    depot = Vans.depot(van)
    firing = await held.begin(van, "Sort")
    try:
        assert completed(van) is during
    finally:
        await held.end(van, firing, depot)
    assert completed(van) is (marks.count("lost") <= most)


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize(("does", "marks", "most", "during"), [
    ("passes one of two on", ("lost", ""), 1, True), ("passes one of two on", ("lost", "lost"), 1, False),
    ("passes one of two on", ("lost", "lost"), 2, True),
    # The third parcel, which the filter refuses, stays, so the counts alone do not decide.
    ("puts one in place of the other", ("lost", "lost", ""), 2, True), ("puts one in place of the other", ("lost", "lost", ""), 1, False),
    ("puts one beside it", ("",), 1, True), ("puts one beside it", ("lost",), 1, False), ("puts one beside it", ("lost",), 2, True),
])
async def test_a_firing_that_passes_some_on_and_puts_others_counts_the_most_it_may_come_to(
    way: str, does: str, marks: tuple[str, ...], most: int, during: bool,
):
    """Of a firing, the larger of what it took and what it may put is counted, as far as the filter accepts either."""
    held = Held(way)

    def pick(parcels: list[Parcel]) -> PassOn[Parcel]:
        return PassOn(held(parcels)[0])

    def swap(parcels: list[Parcel]) -> Results:
        return Results(returned=PassOn(held(parcels)[0]), new=Parcel())

    def split(parcel: Parcel) -> Results:
        return Results(returned=PassOn(held(parcel)), new=Parcel())

    two, new = Arcs.take("parcels", "Returned", list_of=2), Arcs.output("new", "Returned")
    one_of_two = Arcs.output("returned", "Returned", passes_on="parcels", count=1)
    function, taken, put = {
        "passes one of two on": (pick, two, [one_of_two]), "puts one in place of the other": (swap, two, [one_of_two, new]),
        "puts one beside it": (split, Arcs.take("parcel", "Returned"), [Arcs.output("returned", "Returned", passes_on="parcel"), new]),
    }[does]
    van = Vans.van(
        0, 0, [Parcel(mark=mark) for mark in marks], Transition("Sort", function, inputs=[taken], outputs=put, **held.declares),
        criteria=(CompletionCriterion("Returned", at_most=most, filter=LOST),),
    )
    depot = Vans.depot(van)
    firing = await held.begin(van, "Sort")
    try:
        assert completed(van) is during and Vans.keys(depot) == [during]
    finally:
        await held.end(van, firing, depot)


@pytest.mark.parametrize(("marks", "answer"), [
    (("lost", "refused"), True), (("lost", "lost"), True), (("refused", "refused"), False), (("lost", "refused", "refused"), True),
    (("lost", "lost", "lost"), False), (("lost", "smudged"), True), (("smudged", "refused"), False),
])
def test_if_all_the_tokens_there_can_be_are_no_more_than_at_most_it_is_met(marks: tuple[str, ...], answer: bool):
    """At least 1 lost parcel and at most 2. With 2 parcels in all, ``at_most`` is met whatever the filter says, also where
    the filter fails. ``at_least`` still asks it."""
    goal = CompletionCriterion("Returned", at_least=1, at_most=2, filter=Filters.function(unreadable, name="is lost"))
    van = Vans.van(0, 0, [Parcel(mark=mark) for mark in marks], criteria=(goal,))
    assert completed(van) is answer and Vans.keys(Vans.depot(van)) == [answer]


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("filter", ["reads the mark", "fails for what is smudged"])
@pytest.mark.parametrize(("does", "marks", "most", "during"), [
    ("exchanges one", ("refused", "lost"), 2, True), ("exchanges one", ("refused", "lost"), 1, False),
    ("exchanges one", ("refused", "refused"), 2, False), ("exchanges one", ("refused", "lost", "refused"), 2, True),
    ("brings one", ("lost", "refused"), 3, True), ("brings one", ("lost", "refused"), 1, False),
    ("removes one and may put one", ("lost", "refused"), 2, True), ("removes one and may put one", ("lost", "refused"), 1, False),
    ("removes one and may put one", ("lost", "lost"), 2, True), ("removes one and may put one", ("lost", "lost", "refused"), 2, False),
])
async def test_if_all_the_tokens_there_can_be_once_a_firing_has_ended_are_no_more_than_at_most_it_is_met(
    way: str, does: str, marks: tuple[str, ...], most: int, during: bool, filter: str,
):
    """At least 1 lost parcel present, and at most ``most`` of those present, out and coming. A firing takes the first
    parcel and puts one back, brings one, or takes the whole van."""
    held = Held(way, Parcel(mark="lost") if does != "removes one and may put one" else None)
    goal = CompletionCriterion(
        "Returned", at_least=1, at_most=most, filter=LOST if filter == "reads the mark" else Filters.function(unreadable, name="is lost"),
    )
    inputs = [Arcs.take("parcel", "Returned" if does == "exchanges one" else "Orders")]
    van = Vans.van(0, 0, [Parcel(mark=mark) for mark in marks], Place("Orders", int, [1]), Vans.job(
        "Collect", held, inputs, [Arcs.output("returned", "Returned")],
    ), criteria=(goal,))
    around = does == "removes one and may put one"
    depot = sorting_depot(held, van) if around else Vans.depot(van)
    owner = depot if around else van
    firing = await held.begin(owner, "Sort" if around else "Collect")
    try:
        assert completed(van) is during
    finally:
        await held.end(owner, firing, depot)


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize(("reaches", "during"), [((), True), (("Boxes",), False)], ids=["no reach", "a reach"])
async def test_a_token_passed_back_counts_as_unchanged_only_where_no_reach_could_change_it(way: str, reaches: tuple[str, ...], during: bool):
    """A garage is completed while no van in it is loaded. ``Wash`` takes an empty van and passes it back, and with
    a reach it may have loaded it."""
    held = Held(way)

    def wash(parcel: Net) -> PassOn[Net]:
        held(parcel)
        return PassOn(parcel)

    van = NetOperations.build([Place("Boxes", str, port=True)], exposed=True)
    garage = NetOperations.build([
        Place("Vans", Net, [van], nested=True),
        Transition("Wash", wash, inputs=[Arcs.take("parcel", "Vans", reaches=[Arcs.reach(name, at_least=0, at_most=1) for name in reaches])],
                   outputs=[Arcs.output("van", "Vans", passes_on="parcel")], **held.declares),
        CompletionCriterion("Vans", at_most=0, filter=Filters.function(lambda van: bool(van.place("Boxes").tokens), name="is loaded")),
    ], exposed=True, clock=Clock.simulated(NINE))
    assert completed(garage) is True
    firing = await held.begin(garage, "Wash")
    try:
        assert completed(garage) is during
    finally:
        await held.end(garage, firing, garage)
    assert completed(garage) is True


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize(("marks", "during"), [(("refused", "refused"), False), (("lost", "refused"), False), (("lost", "lost"), True)])
async def test_what_a_firing_around_removes_makes_up_only_for_a_parcel_that_the_filter_accepts(
    way: str, marks: tuple[str, str], during: bool,
):
    """``Load`` took the van. It removes one parcel of ``Returned`` and puts one there. With two lost, one
    that it removes is lost."""
    held = Held(way, 1)

    def load(van: Net) -> int:
        held(van)
        NestedNets.take(van, "Returned")
        NestedNets.put(van, "Returned", [Parcel(mark="refused")])
        return 1

    van = Vans.van(0, 0, [Parcel(mark=mark) for mark in marks], criteria=(
        CompletionCriterion("Returned", at_most=marks.count("lost"), filter=LOST),
    ))
    depot = Vans.depot(van, more=[Transition(
        "Load", load, inputs=[Arcs.take("van", "Vans", reaches=[Arcs.reach("Returned", removes=1, count=1)])],
        outputs=[Arcs.output("parked", "Parked")], **held.declares,
    )])
    firing = await held.begin(depot, "Load")
    try:
        assert completed(van) is during
    finally:
        await held.end(depot, firing, depot)


@pytest.mark.parametrize(("signed", "others", "answer"), [(2, 3, True), (1, 3, False), (2, 4, False), (1, 5, False), (5, 0, True)])
def test_several_criteria_can_name_one_place(signed: int, others: int, answer: bool):
    van = Vans.van(0, [Parcel(mark="signed")] * signed + [Parcel()] * others, criteria=(
        CompletionCriterion("Delivered", at_least=2, filter=Filters.equal("mark", "signed")), CompletionCriterion("Delivered", at_most=5),
    ))
    assert completed(van) is answer


def van_with_a_hold(hold: list[Parcel], inside: Any = None, outside: Any = None, **goal: Any) -> Net:
    """A van whose subnet place ``Trailer`` has the port ``Hold``, on which its criterion is. ``Load``
    takes from the port, in the van or, ``inside``, in the trailer."""
    def load(held: Held, place: Any) -> tuple[Any, Any]:
        return Place("Road", Parcel), Vans.job("Load", held, [Arcs.take("parcel", place)], [Arcs.output("road", "Road")])

    trailer = NetOperations.build([
        Place("Hold", Parcel, hold, port=True, keys=("mark",)), *(() if inside is None else load(inside, "Hold")),
    ], exposed=True)
    return Vans.van(
        0, 4, 0, SubnetPlace("Trailer", trailer), *(() if outside is None else load(outside, Port("Trailer", "Hold"))),
        criteria=(*CRITERIA, CompletionCriterion(Port("Trailer", "Hold"), **goal)),
    )


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("side", ["inside", "outside"])
async def test_a_criterion_can_name_a_port_of_a_subnet(way: str, side: str):
    van = van_with_a_hold([Parcel(mark="lost")], at_most=0, filter=LOST)
    depot = Vans.depot(van)
    assert Vans.keys(depot) == [False]
    NestedNets.take(van, Port("Trailer", "Hold"))
    assert completed(van) is True and Vans.keys(depot) == [True]

    for goal, before, during, after in (({"at_least": 1}, True, False, False), ({"at_most": 0}, False, False, True)):
        held = Held(way)
        van = van_with_a_hold([Parcel()], **{side: held}, **goal)
        depot = Vans.depot(van)
        owner = van if side == "outside" else van.subnet("Trailer")
        assert completed(van) is before and Vans.keys(depot) == [before]
        firing = await held.begin(owner, "Load")
        try:
            assert completed(van) is during and Vans.keys(depot) == [during]
        finally:
            await held.end(owner, firing, depot)
        assert completed(van) is after and Vans.keys(depot) == [after]


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("filter", [None, LOST], ids=["no filter", "a filter"])
@pytest.mark.parametrize("side", ["the trailer's", "the van's"])
async def test_a_criterion_counts_what_firings_across_a_port_bring(way: str, side: str, filter: Any):
    """The port has no capacity, and the firing takes nothing there: only what is coming tells of it. ``side`` says whose
    criterion it is; the firing is on the other side."""
    held = Held(way, Parcel())

    def load(place: Any) -> tuple[Any, Any]:
        return Place("Orders", int, [1]), Vans.job("Load", held, [Arcs.take("parcel", "Orders")], [Arcs.output("hold", place)])

    goal = {"at_most": 0, "filter": filter}
    within = side == "the trailer's"
    trailer = NetOperations.build([
        Place("Hold", Parcel, port=True, keys=("mark",)), *([CompletionCriterion("Hold", **goal)] if within else load("Hold")),
    ], exposed=True)
    hold = Port("Trailer", "Hold")
    van = Vans.van(
        0, 4, 0, SubnetPlace("Trailer", trailer), *(load(hold) if within else ()),
        criteria=CRITERIA if within else (*CRITERIA, CompletionCriterion(hold, **goal)),
    )
    depot = Vans.depot(van)
    judged, owner = (trailer, van) if within else (van, trailer)
    assert completed(judged) is True
    if way != "in flight":
        firing = await held.begin(owner, "Load")
        assert completed(judged) is False
        await NetOperations.cancel(owner, firing=firing.id)
        assert completed(judged) is True
        held.calls = 0
    firing = await held.begin(owner, "Load")
    try:
        assert completed(judged) is False
    finally:
        await held.end(owner, firing, depot)
    assert completed(judged) is (filter is not None)
    NestedNets.take(van, hold)
    assert completed(judged) is True


@UNDER_WAY
@pytest.mark.asyncio
async def test_a_criterion_of_a_subnet_counts_what_firings_around_it_take(way: str):
    """A parcel that a firing of the van took from the port counts for the trailer's ``at_most`` until it lands."""
    held = Held(way)
    trailer = NetOperations.build([Place("Hold", Parcel, [Parcel()], port=True), CompletionCriterion("Hold", at_most=0)], exposed=True)
    van = Vans.van(0, 4, 0, SubnetPlace("Trailer", trailer), Place("Road", Parcel), Vans.job(
        "Load", held, [Arcs.take("parcel", Port("Trailer", "Hold"))], [Arcs.output("road", "Road")],
    ))
    depot = Vans.depot(van)
    assert completed(trailer) is False
    firing = await held.begin(van, "Load")
    try:
        assert completed(trailer) is False
    finally:
        await held.end(van, firing, depot)
    assert completed(trailer) is True


def tank(litres: Any, kind: Any = "whole", *more: Any, **declared: Any) -> Net:
    return NetOperations.build([
        QuantitativePlace("Tank", kind, litres, **declared), Place("Orders", int, [1]), Place("Done", int), *more,
        CompletionCriterion("Tank", at_least=10, at_most=50),
    ], exposed=True, clock=Clock.simulated(NINE))


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize(("litres", "take", "put", "during"), [
    (20, 15, None, False), (45, 10, None, True), (55, 10, None, False), (45, None, 5, True), (45, None, 6, False), (5, None, 10, False),
    (45, 10, 12, True), (45, 10, 16, False), (60, 60, 20, False),
])
@pytest.mark.parametrize("kind", ["whole", "real"])
async def test_a_criterion_on_a_quantitative_place_counts_amounts(way: str, litres: int, take: Any, put: Any, during: bool, kind: str):
    held = Held(way, 1)
    net = tank(litres, kind, Vans.job(
        "Pump", held, [Arcs.take("parcel", "Orders"), *([] if take is None else [Arcs.take("out", "Tank", amount=take)])],
        [Arcs.output("done", "Done"), *([] if put is None else [Arcs.output("in", "Tank", amount=put)])],
    ))
    firing = await held.begin(net, "Pump")
    try:
        assert completed(net) is during
    finally:
        await held.end(net, firing, net)
    assert completed(net) is (10 <= litres - (take or 0) + (put or 0) <= 50)


@pytest.mark.parametrize(("litres", "answer"), [
    (9.995, True), (9.98, False), (50.005, True), (50.02, False), (10.0, True), (50.0, True), (30.0, True),
])
def test_a_criterion_on_a_real_place_is_judged_with_its_tolerances(litres: float, answer: bool):
    assert completed(tank(litres, "real", absolute_tolerance=0.01)) is answer
    assert completed(tank(litres, "real")) is (10 <= litres <= 50), "without a tolerance of its own"


@UNDER_WAY
@pytest.mark.asyncio
async def test_an_amount_of_any_size_that_is_coming_is_more_than_any_most(way: str):
    held = Held(way, Results(**{"done": 1, "in": 3}))
    net = tank(20, "whole", Vans.job(
        "Pump", held, [Arcs.take("parcel", "Orders")], [Arcs.output("done", "Done"), Arcs.output("in", "Tank", at_most="any")],
    ))
    assert completed(net) is True
    firing = await held.begin(net, "Pump")
    try:
        assert completed(net) is False
    finally:
        await held.end(net, firing, net)
    assert completed(net) is True


def test_a_net_inside_counts_only_through_a_filter():
    def carrying(trailer: Net, *criteria: CompletionCriterion) -> Net:
        return Vans.van(0, 4, 0, Place("Hitch", Net, [trailer], nested=True), criteria=(*CRITERIA, *criteria))

    asks = CompletionCriterion("Hitch", at_least=1, filter=COMPLETED)
    assert completed(carrying(Vans.van(to_deliver=1))) is True
    assert completed(carrying(Vans.van(to_deliver=1), asks)) is False
    assert completed(carrying(Vans.van(delivered=4), asks)) is True
    assert completed(carrying(Vans.van(delivered=4, criteria=()), asks)) is False, "the key is absent"


class Convoy:
    """A token that carries the nets it was made with."""

    def __init__(self, **nets: Net) -> None:
        self.nets = nets

    def __petritype_nets__(self) -> dict[str, Net]:
        return self.nets


@pytest.mark.parametrize(("first", "second"), itertools.combinations_with_replacement(("done", "not done", "none"), 2))
def test_the_key_is_true_false_or_absent_by_the_nets_of_the_token(first: str, second: str):
    def van(what: str) -> Net:
        return Vans.van(delivered=4 if what == "done" else 0, criteria=() if what == "none" else CRITERIA)

    key: Any = False if "not done" in (first, second) else True if "done" in (first, second) else "absent"
    for left, right in ((first, second), (second, first)):
        depot = Vans.depot(Convoy(left=van(left), right=van(right)), Convoy(), type=Convoy)
        assert Vans.keys(depot) == [key, "absent"]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["left to the net", "by name", "step", "sequential run", "concurrent run"])
async def test_an_arc_on_completed_waits_until_the_net_is_completed(how: str):
    seen = []

    def park(van: Net) -> int:
        seen.append((len(van.place("To deliver").tokens), len(van.place("Delivered").tokens)))
        return 1

    van = Vans.van(to_deliver=3, delivered=1)
    depot = Vans.depot(van, park=park)
    if how.endswith("run"):
        mode = ExecutionMode.SEQUENTIAL if how.startswith("sequential") else ExecutionMode.CONCURRENT
        summary = await Runner.run(RunContext(net=depot, mode=mode))
        assert summary.counts.launched == 4
    else:
        for left in (3, 2, 1):
            assert not Vans.may_park(depot) and len(van.place("To deliver").tokens) == left
            if how == "by name":
                with pytest.raises(NotEnabledError):
                    await NetOperations.fire(depot, "Park")
            elif how == "step":
                assert await NetOperations.step(depot) == []
            await (NetOperations.fire(depot, wait=True) if how == "left to the net" else NetOperations.fire(van, "Deliver", wait=True))
        assert Vans.may_park(depot) and Vans.parked(depot) == 0
        if how == "step":
            assert len(await NetOperations.step(depot)) == 1
        else:
            await NetOperations.fire(depot, "Park" if how == "by name" else None, wait=True)
    assert seen == [(0, 4)] and Vans.parked(depot) == 1


ABSENT = "key 'completed' of token 1 at place 'Vans' is absent: its nets declare no completion criteria"


@petri_net(name="a depot of a van without criteria")
def plain_depot() -> Net:
    return Vans.depot(Vans.van(delivered=4, criteria=()), park=takes_a_van)


def takes_a_van(van: Net) -> int:
    return 1


@pytest.mark.asyncio
async def test_an_absent_key_is_told_where_the_transition_is_not_enabled():
    depot = Vans.depot(Vans.van(delivered=4, criteria=()))
    for status in (TransitionStatuses.of(depot, "Park"), TransitionStatuses.of_net(depot)["Park"]):
        assert not status.enabling.enabled and status.failure_inside is None
        assert status.no_completion_criteria is not None
        assert (status.no_completion_criteria.place, status.no_completion_criteria.id) == ("Vans", 1)
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(depot, "Park")
    assert str(refused.value).endswith(f"no binding; {ABSENT}")
    assert refused.value.no_completion_criteria == TransitionStatuses.of(depot, "Park").no_completion_criteria

    unfinished = Filters.equal("completed", False)
    assert not Vans.may_park(Vans.depot(Vans.van(delivered=4, criteria=()), filter=unfinished))
    assert Vans.may_park(Vans.depot(Vans.van(), filter=unfinished))
    for others in ([], [Vans.van()]):
        told = TransitionStatuses.of(Vans.depot(Vans.van(), *others), "Park")
        assert not told.enabling.enabled and told.no_completion_criteria is None, "each van declares criteria"
    assert TransitionStatuses.of(Vans.depot(Vans.van(delivered=4), Vans.van(criteria=())), "Park").no_completion_criteria is None


@pytest.mark.asyncio
async def test_the_wire_tells_that_the_key_is_absent():
    harness = Harness(plain_depot)
    await harness.loaded("a depot of a van without criteria")
    state = result(await harness.send("get_state"))
    assert state["transitions"]["Park"]["no_completion_criteria"] == {"place": "Vans", "id": "1"}
    [refused] = await harness.send("fire", {"transition": "Park"})
    assert refused["error"]["code"] == "not_enabled" and refused["error"]["message"].endswith(ABSENT)


@petri_net(name="a depot that a van comes to")
def arriving() -> Net:
    return Vans.depot(park=takes_a_van, more=[
        Place("Road", Net, [Vans.van(delivered=4, criteria=())], nested=True, autonomous=False),
        Transition("Arrive", lambda van: PassOn(van), inline=True, inputs=[Arcs.take("van", "Road")],
                   outputs=[Arcs.output("vans", "Vans", passes_on="van")]),
    ])


@pytest.mark.asyncio
async def test_an_enabled_line_tells_that_the_key_is_absent():
    harness = Harness(arriving)
    await harness.loaded("a depot that a van comes to")
    assert "no_completion_criteria" not in result(await harness.send("get_state"))["transitions"]["Park"]
    lines = await harness.send("fire", {"transition": "Arrive"})
    [entry] = [line["params"]["transitions"]["Park"] for line in lines
               if line.get("method") == "enabled" and "Park" in line["params"]["transitions"]]
    assert entry["no_completion_criteria"] == {"place": "Vans", "id": "1"} and entry["enabling_degree"] == 0


def test_completed_and_quiescent_are_independent():
    done = Vans.van(0, 4, 0, Place("Truck", Parcel), Transition(
        "Unload", deliver, inline=True, inputs=[Arcs.take("parcel", "Delivered")], outputs=[Arcs.output("truck", "Truck")],
    ))
    depot = Vans.depot(done, Vans.van(delivered=2))
    assert Vans.keys(depot) == [True, False]
    assert Yard.quiescent(depot, "Vans") == [False, True]


@MODES
@pytest.mark.asyncio
async def test_completion_stops_and_refuses_nothing(mode: ExecutionMode):
    goal = (CompletionCriterion("Delivered", at_least=1),)
    summary = await Runner.run(RunContext(net=(van := Vans.van(to_deliver=5, criteria=goal)), mode=mode))
    assert summary.counts.launched == 5 and completed(van) is True

    depot = Vans.depot(Vans.van(), filter=None)
    assert Vans.keys(depot) == [False]
    await Runner.run(RunContext(net=depot, mode=mode))
    assert Vans.parked(depot) == 1


def unreadable(parcel: Parcel) -> bool:
    if parcel.mark == "smudged":
        raise BROKEN
    return parcel.mark == "lost"


SMUDGED = CompletionCriterion("Returned", at_most=0, filter=Filters.function(unreadable, name="is lost"))
FAILED = (
    "key 'completed' of token 1 at place 'Vans' is false because the completion criterion on 'Returned' in its net could not "
    "be judged: ValueError: the label cannot be read"
)


@petri_net(name="a depot of a van that cannot be judged")
def smudged_depot() -> Net:
    return Vans.depot(Vans.van(0, 4, [Parcel(mark="smudged")], criteria=(*CRITERIA, SMUDGED)), park=takes_a_van)


@pytest.mark.asyncio
async def test_a_criterion_whose_filter_fails_makes_the_key_false():
    depot = smudged_depot()
    [van] = depot.place("Vans").tokens
    assert Vans.keys(depot) == [False] and completed(van) is False
    status = TransitionStatuses.of(depot, "Park")
    told = status.failure_inside
    assert not status.enabling.enabled and not status.enabling_failed and told is not None
    assert (told.key, told.place, told.token, told.transition, told.criterion) == ("completed", "Vans", 1, None, "Returned")
    assert told.error is BROKEN and [(step.place, step.token) for step in told.path] == [("Vans", 1)]
    assert TransitionStatuses.of_net(depot)["Park"].failure_inside == told
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(depot, "Park")
    assert str(refused.value).endswith(f"no binding; {FAILED}") and refused.value.__cause__ is BROKEN

    returned = [Parcel(mark="smudged")]
    for unmet in (Vans.van(1, 4, returned, criteria=(SMUDGED, *CRITERIA)), Vans.van(1, 4, returned, criteria=(*CRITERIA, SMUDGED)),
                  Vans.van(0, 4, [*returned, Parcel(mark="lost")], criteria=(*CRITERIA, SMUDGED))):
        status = TransitionStatuses.of(Vans.depot(unmet), "Park")
        assert not status.enabling.enabled and status.failure_inside is None, "it is not completed, whatever the filter says"

    enough = CompletionCriterion("Returned", at_least=1, filter=Filters.function(unreadable, name="is lost"))
    assert Vans.may_park(Vans.depot(Vans.van(0, 4, [*returned, Parcel(mark="lost")], criteria=(enough,)))), "one is enough"


@pytest.mark.asyncio
async def test_a_failure_deeper_down_is_named_through_the_criterion_that_reads_it():
    """The van asks that its trailer be quiescent, and a guard of the trailer fails."""
    trailer = Yard.car(1, guard=Guards.function(Counted(BROKEN), name="willing"))
    asks = CompletionCriterion("Hitch", at_least=1, filter=Filters.equal("quiescent", True))
    van = Vans.van(0, 4, 0, Place("Hitch", Net, [trailer], nested=True), criteria=(*CRITERIA, asks))
    depot = Vans.depot(van)
    told = TransitionStatuses.of(depot, "Park").failure_inside
    assert told is not None and told.error is BROKEN
    assert (told.key, told.transition, told.criterion) == ("completed", "Drain oil", None)
    assert [step.place for step in told.path] == ["Vans", "Hitch"]
    NetOperations.switch_off(trailer, "Drain oil")
    assert Vans.may_park(depot)


def test_a_failure_deeper_down_that_changes_nothing_is_not_named():
    """The criterion's filter refuses the trailer whatever its guard would have said."""
    trailer = Yard.car(1, guard=Guards.function(Counted(BROKEN), name="willing"))
    never = Filters.all_of(Filters.equal("quiescent", True), Filters.function(lambda trailer: False, name="never"))
    asks = CompletionCriterion("Hitch", at_least=1, filter=never)
    van = Vans.van(0, 4, 0, Place("Hitch", Net, [trailer], nested=True), criteria=(*CRITERIA, asks))
    status = TransitionStatuses.of(Vans.depot(van), "Park")
    assert not status.enabling.enabled and status.failure_inside is None


@pytest.mark.asyncio
async def test_a_failure_in_a_port_of_a_subnet_is_named_by_the_way_through_it():
    """The way down to a net in a port of a subnet goes into the subnet and then through the port."""
    parked = Vans.van(0, 4, [Parcel(mark="smudged")], criteria=(SMUDGED,))
    trailer = NetOperations.build([Place("Bay", Net, [parked], nested=True, port=True)], exposed=True)
    asks = CompletionCriterion(Port("Trailer", "Bay"), at_least=1, filter=COMPLETED)
    depot = Vans.depot(Vans.van(0, 4, 0, SubnetPlace("Trailer", trailer), criteria=(*CRITERIA, asks)))
    told = TransitionStatuses.of(depot, "Park").failure_inside
    assert told is not None and told.error is BROKEN and told.criterion == "Returned"
    assert [(step.place, step.token) for step in told.path] == [("Vans", 1), ("Trailer", None), ("Bay", 1)]

    # The filter of a criterion on a port, which fails itself, is named by the port.
    failing = van_with_a_hold([Parcel(mark="smudged")], at_most=0, filter=Filters.function(unreadable, name="is lost"))
    depot = Vans.depot(failing)
    told = TransitionStatuses.of(depot, "Park").failure_inside
    assert told is not None and told.criterion == Port("Trailer", "Hold")
    with pytest.raises(NotEnabledError, match="because the completion criterion on port 'Hold' of 'Trailer' in its net"):
        await NetOperations.fire(depot, "Park")


@pytest.mark.asyncio
async def test_a_failure_in_a_net_that_a_firing_took_is_named_at_the_criterion():
    """No place holds the trailer while a firing of the van has it, so no way down leads to it."""
    held = Held("reserved")
    trailer = Vans.van(0, 4, [Parcel(mark="smudged")], criteria=(SMUDGED,))
    asks = CompletionCriterion("Hitch", at_most=0, filter=COMPLETED)
    van = Vans.van(0, 4, 0, Place("Hitch", Net, [trailer], nested=True), Place("Yard", Net, nested=True), Transition(
        "Unhitch", lambda parcel: PassOn(parcel), waits_for_launch=True, inline=True,
        inputs=[Arcs.take("parcel", "Hitch")], outputs=[Arcs.output("yard", "Yard", passes_on="parcel")],
    ), criteria=(*CRITERIA, asks))
    depot = Vans.depot(van)
    firing = await held.begin(van, "Unhitch")
    told = TransitionStatuses.of(depot, "Park").failure_inside
    assert told is not None and told.error is BROKEN
    assert (told.transition, told.criterion) == (None, "Hitch") and [step.place for step in told.path] == ["Vans"]
    await NetOperations.cancel(van, firing=firing.id)
    told = TransitionStatuses.of(depot, "Park").failure_inside
    assert told is not None and told.criterion == "Returned" and [step.place for step in told.path] == ["Vans", "Hitch"]


@pytest.mark.asyncio
async def test_the_wire_names_a_criterion_that_could_not_be_judged():
    harness = Harness(smudged_depot)
    await harness.loaded("a depot of a van that cannot be judged")
    state = result(await harness.send("get_state"))
    [van] = state["marking"]["places"]["Vans"]["tokens"][0]["nets"]
    assert state["transitions"]["Park"]["failure_inside"] == {
        "key": "completed", "place": "Vans", "token": "1", "path": [{"place": "Vans", "token": "1", "net": ""}],
        "nested_id": van["nested_id"], "criterion": {"place": "Returned"}, "error_type": "ValueError",
        "message": "the label cannot be read",
    }
    [refused] = await harness.send("fire", {"transition": "Park"})
    assert refused["error"]["message"].endswith(FAILED)


@pytest.mark.counts_calls
@pytest.mark.asyncio
async def test_the_key_completed_is_worked_out_only_when_it_is_read():
    asked = Counted(False)
    goal = Filters.function(lambda parcel: asked(1), name="is lost")
    criteria = (CompletionCriterion("Returned", at_most=0, filter=goal), CompletionCriterion("Returned", at_most=1, filter=goal))
    van = Vans.van(0, 4, [Parcel()] * 2, criteria=criteria)
    depot = Vans.depot(van, filter=None)
    TransitionStatuses.of_net(depot)
    TransitionStatuses.of_net(van)
    await Runner.run(RunContext(net=van))
    assert asked.asked() == 0, "nothing reads the key"
    present = Vans.depot(Vans.van(0, 4, [Parcel()], criteria=criteria), filter=Filters.present("completed"))
    assert Vans.may_park(present) and asked.asked() == 0, "whether the key is there is told without working it out"

    other = Transition("Tow", takes_a_van, inline=True, inputs=[Arcs.take("van", "Vans", filter=Filters.not_equal("completed", False))],
                       outputs=[Arcs.output("parked", "Parked")])
    depot = Vans.depot(Vans.van(0, 4, [Parcel()] * 2, criteria=criteria), more=[other])
    statuses = TransitionStatuses.of_net(depot)
    assert statuses["Park"].enabling.enabled and statuses["Tow"].enabling.enabled
    assert asked.asked() == 2, "once of each parcel, in one piece of work"
    assert Vans.may_park(depot) and asked.asked() == 0, "nothing has changed since"
    asked.says = BROKEN
    [van] = depot.place("Vans").tokens
    NestedNets.put(van, "To deliver", [Parcel()])
    NestedNets.put(van, "Returned", [Parcel()])
    asked.calls = 0
    TransitionStatuses.of_net(depot)
    assert asked.asked() == 3, "a call that failed is not made again in its piece of work"
    asked.says = False
    assert Vans.may_park(depot) and asked.asked() == 3, "and is made again in the next"


@pytest.mark.counts_calls
def test_a_change_that_no_criterion_reads_has_no_filter_asked_again():
    asked = Counted(False)
    van = Vans.van(0, 4, [Parcel()], criteria=(CompletionCriterion("Returned", at_most=0, filter=Filters.function(
        lambda parcel: asked(1), name="is lost",
    )),))
    assert completed(van) is True and asked.asked() == 1
    NestedNets.put(van, "To deliver", [Parcel()])
    NetOperations.switch_off(van, "Deliver")
    assert completed(van) is True and asked.asked() == 0
    NestedNets.put(van, "Returned", [Parcel()])
    assert completed(van) is True and asked.asked() == 2


@pytest.mark.counts_calls
@pytest.mark.asyncio
async def test_a_filter_is_not_asked_where_the_counts_decide():
    """What is coming is more than the most by itself, also of a firing that took as many as it may put."""
    asked, held = Counted(False), Held("reserved", Parcel())
    van = Vans.van(0, 0, 2, Vans.job(
        "Sort", held, [Arcs.take("parcel", "Returned")], [Arcs.output("returned", "Returned")],
    ), criteria=(CompletionCriterion("Returned", at_most=0, filter=Filters.function(lambda parcel: asked(1), name="is lost")),))
    firing = await held.begin(van, "Sort")
    assert completed(van) is False and asked.asked() == 0
    await NetOperations.cancel(van, firing=firing.id)
    assert completed(van) is True and asked.asked() == 2


@pytest.mark.asyncio
async def test_a_kept_answer_misses_no_change_of_completion():
    async def lands() -> None:
        van = Vans.van(to_deliver=1, delivered=3)
        depot = Vans.depot(van)
        assert not Vans.may_park(depot)
        await NetOperations.fire(van, "Deliver", wait=True)
        assert Vans.may_park(depot)

    async def is_reserved_and_cancelled() -> None:
        held = Held("reserved")
        van = Vans.van(0, 4, 0, Place("Truck", Parcel), Vans.job(
            "Unload", held, [Arcs.take("parcel", "Delivered")], [Arcs.output("truck", "Truck")],
        ))
        depot = Vans.depot(van)
        assert Vans.may_park(depot)
        firing = await held.begin(van, "Unload")
        assert not Vans.may_park(depot)
        await NetOperations.cancel(van, firing=firing.id)
        assert Vans.may_park(depot)

    async def is_put_from_outside() -> None:
        van = Vans.van(delivered=3)
        depot = Vans.depot(van)
        assert not Vans.may_park(depot)
        NestedNets.put(van, "Delivered", [Parcel()])
        assert Vans.may_park(depot)
        NestedNets.put(van, "To deliver", [Parcel()])
        assert not Vans.may_park(depot)

    async def is_a_parameter() -> None:
        goal = CompletionCriterion("Returned", at_most=0, filter=Filters.equal("mark", Parameter("sought")))
        van = Vans.van(0, 4, [Parcel(mark="lost")], criteria=(goal,), params={"sought": "lost"})
        depot = Vans.depot(van)
        for sought, answer in (("lost", False), ("late", True), ("lost", False)):
            NetParams.set(van, "sought", sought)
            assert Vans.may_park(depot) is answer

    async def is_further_inside() -> None:
        trailer = Vans.van(to_deliver=1, delivered=3)
        asks = CompletionCriterion("Hitch", at_least=1, filter=COMPLETED)
        van = Vans.van(0, 4, 0, Place("Hitch", Net, [trailer], nested=True), criteria=(*CRITERIA, asks))
        depot = Vans.depot(van)
        assert not Vans.may_park(depot)
        await NetOperations.fire(trailer, "Deliver", wait=True)
        assert Vans.may_park(depot)

    async def is_who_drives() -> None:
        asks = CompletionCriterion("Hitch", at_least=1, filter=Filters.equal("quiescent", True))
        van = Vans.van(0, 4, 0, Place("Hitch", Net, [Yard.car(1)], nested=True), criteria=(*CRITERIA, asks))
        depot = Vans.depot(van)
        for driven in (False, True, False):
            van.place("Hitch").autonomous = not driven
            assert Vans.may_park(depot) is driven

    async def is_outside_the_net() -> None:
        valve = Counted(True)
        asks = CompletionCriterion("Hitch", at_least=1, filter=Filters.equal("quiescent", True))
        van = Vans.van(0, 4, 0, Place("Hitch", Net, [Yard.car(1, **external(valve))], nested=True), criteria=(*CRITERIA, asks))
        depot = Vans.depot(van)
        for open in (True, False, True):
            valve.says = open
            assert Vans.may_park(depot) is not open

    for change in (
        lands, is_reserved_and_cancelled, is_put_from_outside, is_a_parameter, is_further_inside, is_who_drives, is_outside_the_net,
    ):
        await change()


def test_a_filter_can_ask_twice_for_one_key():
    """Whether the key is there is told without working it out, and says nothing of its value."""
    both = Filters.all_of(Filters.present("completed"), COMPLETED, Filters.present("completed"))
    for done in (False, True):
        inside = Vans.van(delivered=4 if done else 0)
        van = Vans.van(0, 4, 0, Place("Hitch", Net, [inside], nested=True), criteria=(CompletionCriterion("Hitch", at_least=1, filter=both),))
        assert completed(van) is done and Vans.may_park(Vans.depot(Vans.van(delivered=4 if done else 0), filter=both)) is done

    valve = Counted(True)
    asks = CompletionCriterion("Hitch", at_least=1, filter=Filters.equal("quiescent", True))
    van = Vans.van(0, 4, 0, Place("Hitch", Net, [Yard.car(1, **external(valve))], nested=True), criteria=(asks,))
    depot = Vans.depot(van, filter=both)
    for open in (True, False, True):
        valve.says = open
        assert Vans.may_park(depot) is not open


def test_the_key_completed_is_reserved():
    with pytest.raises(ValueError) as refused:
        Place("Vans", Net, nested=True, keys={"completed": Key(lambda van: True, kind=bool)})
    assert (
        "place 'Vans' declares a key 'completed', a name that the library keeps at a place that holds nets; give the key another name"
    ) in str(refused.value)
    assert Place("Orders", int, [7], keys={"completed": Key(lambda order: True, kind=bool)}).tokens == [7], "the name is free there"
    with pytest.raises(ValueError) as refused:
        Vans.depot(Vans.van(), filter=None, more=(
            Place("Orders", bool, [True], keys={"done": Key(lambda order: order, kind=bool)}), Place("Out", int),
            Transition("Pair", lambda van, order: 1, inline=True, outputs=[Arcs.output("out", "Out")],
                       inputs=[Arcs.take("van", "Vans"), Arcs.take("order", "Orders")],
                       guard=Guards.same_key(("van", "completed"), ("order", "done"))),
        ))
    assert "pairs by key 'completed' of place 'Vans', which only the filter of an arc or a query reads" in str(refused.value)


ON = "completion criterion on "


def test_a_net_with_faulty_criteria_tells_every_fault():
    trailer = NetOperations.build([Place("Hold", Parcel, port=True), Place("Attic", Parcel)])
    with pytest.raises(ValueError) as refused:
        NetOperations.build([
            Place("Delivered", Parcel, keys=("mark",)), SubnetPlace("Trailer", trailer), QuantitativePlace("Tank", "whole"),
            Transition("Lose", deliver, inputs=[Arcs.take("parcel", "Nowhere")], outputs=[Arcs.output("delivered", "Delivered")]),
            CompletionCriterion("Garage", at_least=1),
            CompletionCriterion("Trailer", at_least=1),
            CompletionCriterion(Port("Trailer", "Attic"), at_least=1),
            CompletionCriterion(Port("Delivered", "Hold"), at_least=1),
            CompletionCriterion("Delivered"),
            CompletionCriterion("Delivered", at_least=5, at_most=2),
            CompletionCriterion("Tank", at_least=1, filter=LOST),
            CompletionCriterion("Delivered", at_most=0, filter=Filters.equal("colour", "red")),
        ])
    told = str(refused.value)
    faults = [
        "Input arc references unknown place: Nowhere",
        ON + "'Garage': the net has no such place",
        ON + "'Trailer': a subnet place holds no tokens of its own; name one of its ports, Port('Trailer', port)",
        ON + "port 'Attic' of 'Trailer': subnet place 'Trailer' has no port 'Attic'",
        ON + "port 'Hold' of 'Delivered': 'Delivered' is not a subnet place",
        ON + "'Delivered' declares neither at_least nor at_most; declare one of them, or both",
        ON + "'Delivered' has at_least 5 above its at_most 2, so no number meets it",
        ON + "'Tank' has a filter, but a quantitative place holds an amount and no tokens for it to choose among",
        ON + "'Delivered': filter 'equal' names key 'colour', which 'Delivered' does not declare",
    ]
    at = [told.index(each) for each in faults]
    assert at == sorted(at), "in the order declared, the criteria last"


@pytest.mark.parametrize(("criterion", "why"), [
    (CompletionCriterion("Delivered", at_least=-1), ON + "'Delivered' has at_least -1; a number of tokens is 0 or more"),
    (CompletionCriterion("Delivered", at_most=2.5), ON + "'Delivered' has at_most 2.5; a number of tokens is a whole number"),
    (CompletionCriterion("Tank", at_least=1.5), ON + "'Tank': its at_least is 1.5, a float, not a whole number, which is an int"),
    (CompletionCriterion("Delivered", at_most=0, filter=Filters.over_all(list, name="every one")),
     ON + "'Delivered' has the filter over all 'every one'; a criterion counts the tokens its filter accepts one by one. Give "
     "it a filter of one token, Filters.function"),
    (CompletionCriterion("Hitch", at_most=0, filter=Filters.nothing_in_flight_inside()),
     ON + "'Hitch' has the filter 'nothing_in_flight_inside', which only an arc has"),
    (CompletionCriterion("Hitch", at_most=0, filter=Filters.equal("completed", "yes")),
     ON + "'Hitch': filter 'equal' compares key 'completed' of 'Hitch', true or false, with \"yes\""),
    (CompletionCriterion("Delivered", at_most=0, filter=Filters.equal("mark", Parameter("sought"))),
     "names parameter 'sought', which the net does not have"),
], ids=["below 0", "no whole number", "another kind", "over all", "nothing in flight", "a value of another kind", "a parameter"])
def test_a_criterion_that_could_not_be_judged_is_refused(criterion: CompletionCriterion, why: str):
    with pytest.raises(ValueError) as refused:
        Vans.van(0, 0, 0, QuantitativePlace("Tank", "whole"), Place("Hitch", Net, nested=True), criteria=(criterion,))
    assert why in str(refused.value)


def test_two_functions_of_one_name_are_refused_across_a_criterion_and_an_arc():
    same = Transition("Store", deliver, inline=True, outputs=[Arcs.output("delivered", "Delivered")], inputs=[
        Arcs.take("parcel", "Returned", filter=Filters.function(lambda parcel: True, name="is lost")),
    ])
    with pytest.raises(ValueError, match="is lost"):
        Vans.van(0, 0, 0, same, criteria=(SMUDGED,))


@petri_net(name="a van that seeks")
def seeking(sought: Optional[str] = "lost") -> Net:
    goal = CompletionCriterion("Returned", at_most=0, filter=Filters.equal("mark", Parameter("sought")))
    return Vans.van(0, 4, [Parcel(mark="lost")], criteria=(goal,), params={"sought": sought})


def test_a_parameter_that_a_criterion_could_not_compare_is_refused():
    van, saved = seeking(), NetJson.save(seeking())
    why = f"{ON}'Returned': filter 'equal' compares key 'mark' of 'Returned', a string, with parameter 'sought', which is null, NoneType"
    for act in (
        lambda: seeking(sought=None), lambda: NetParams.set(van, "sought", None),
        lambda: NetJson.load_into(van, {**saved, "params": {"sought": None}}),
    ):
        with pytest.raises(ValueError) as refused:
            act()
        assert why in str(refused.value)
    assert van.params["sought"] == "lost" and completed(van) is False


@pytest.mark.parametrize("change", [{"at_least": 9}, {"place": "To deliver"}, {"filter": LOST}])
def test_the_criteria_of_a_net_are_fixed(change: dict):
    van = Vans.van()
    [(name, value)] = change.items()
    with pytest.raises((ValueError, AttributeError, TypeError)):
        setattr(van.completion_criteria[0], name, value)
    with pytest.raises(AttributeError):
        van.completion_criteria = ()


def delivery_van() -> Net:
    return Vans.van(0, 3, [Parcel(mark="lost")], criteria=(*CRITERIA, CompletionCriterion(
        "Returned", at_most=0, filter=Filters.function(unreadable, name="is lost"),
    )))


@pytest.fixture
def registered() -> Iterator[None]:
    Templates.register("a delivery van", delivery_van)
    yield
    Templates.forget("a delivery van")


def test_a_copy_and_a_loaded_net_keep_their_criteria(registered: None):
    van = Templates.build("a delivery van")
    declared = van.completion_criteria
    assert len(declared) == 3
    NestedNets.put(van, "Delivered", [Parcel()])
    NestedNets.take(van, "Returned")
    assert completed(van) is True
    saved = NetJson.save(van)
    assert "complet" not in json.dumps(saved)
    live = Templates.build("a delivery van")
    assert completed(live) is False
    NetJson.load_into(live, saved)
    plain = NetOperations.build([
        Place("To deliver", Parcel), Place("Delivered", Parcel, [Parcel()] * 4), Place("Returned", Parcel), *declared,
    ], exposed=True)  # a key made from a field's name cannot be pickled
    for other in (live, NetJson.restore(saved), copy.deepcopy(van), copy.copy(van), pickle.loads(pickle.dumps(plain))):
        assert other.completion_criteria == declared and completed(other) is True
        NestedNets.put(other, "To deliver", [Parcel()])
        assert completed(other) is False and completed(van) is True, "each is judged by its own places"


@petri_net(name="a van and its trailer")
def van_and_trailer() -> Net:
    trailer = NetOperations.build([Place("Hold", Parcel, port=True, keys=("mark",)), QuantitativePlace("Fuel", "real", port=True)])
    return Vans.van(0, 4, 0, SubnetPlace("Trailer", trailer), QuantitativePlace("Tank", "real", 20), criteria=(
        CompletionCriterion("Delivered", at_least=4, at_most=9), CompletionCriterion("Returned", at_most=0, filter=LOST),
        CompletionCriterion(Port("Trailer", "Hold"), at_most=0, filter=Filters.function(unreadable, name="is lost")),
        CompletionCriterion("Tank", at_least=10),
        CompletionCriterion("Delivered", at_most=1, filter=Filters.equal("mark", "late")),
        CompletionCriterion(Port("Trailer", "Fuel"), at_most=2),
    ))


@petri_net(name="a van without criteria")
def van_without_criteria() -> Net:
    return Vans.van(delivered=4, criteria=())


@pytest.mark.asyncio
async def test_the_topology_gives_the_criteria():
    harness = Harness(van_and_trailer, van_without_criteria)
    await harness.loaded("a van and its trailer")
    topology = result(await harness.send("get_state"))["topology"]
    assert json.dumps(topology["completion_criteria"]) == json.dumps([
        {"place": "Delivered", "at_least": 4, "at_most": 9},
        {"place": "Returned", "at_most": 0, "filter": {"function": "equal", "key": "mark", "value": "lost"}},
        {"place": "Trailer", "port": "Hold", "at_most": 0, "filter": {"function": "is lost"}},
        {"place": "Tank", "at_least": 10.0},
        {"place": "Delivered", "at_most": 1, "filter": {"function": "equal", "key": "mark", "value": "late"}},
        {"place": "Trailer", "port": "Fuel", "at_most": 2.0},
    ]), "in this order, and an amount in numbers of its place's kind"
    await harness.loaded("a van without criteria")
    assert "completion_criteria" not in result(await harness.send("get_state"))["topology"]


@petri_net(name="a depot of vans")
def depot_of_vans() -> Net:
    return Vans.depot(Vans.van(delivered=4), Vans.van(), Vans.van(criteria=()), park=takes_a_van, more=[
        Place("Shed", Net, [Vans.van(delivered=4)], nested=True), CompletionCriterion("Shed", at_least=1, filter=COMPLETED),
    ])


@pytest.mark.asyncio
async def test_a_state_shows_the_key_completed_only_where_an_arc_filters_on_it():
    harness = Harness(depot_of_vans)
    await harness.loaded("a depot of vans")
    state = result(await harness.send("get_state"))
    keys = {place["name"]: place.get("keys") for place in state["topology"]["places"]}
    assert keys == {"Vans": [{"name": "completed", "kind": "boolean", "optional": True}], "Parked": None, "Shed": None}
    assert [token["keys"] for token in state["marking"]["places"]["Vans"]["tokens"]] == [{"completed": True}, {"completed": False}, {}]
    assert "keys" not in state["marking"]["places"]["Shed"]["tokens"][0]
    asks = {"function": "equal", "key": "completed", "value": True}
    found = result(await harness.send("query", {"filter": asks}))
    assert [(match["place"], match["token"]["id"]) for match in found["matches"]] == [("Vans", "1"), ("Shed", "4")]
    assert result(await harness.send("distinct", {"key": "completed"}))["values"] == [True, False]

    result(await harness.send("set_filter", {"filter": asks}))
    lines = await harness.send("inject", {
        "path": [{"place": "Vans", "token": "1", "net": ""}], "place": "To deliver", "token": {"mark": ""},
    })
    result(lines)
    assert not [line for line in lines if line.get("method") in ("added", "removed", "hidden")
                and line["params"].get("nested_id") is None], "no line tells that the key has turned"
    page = result(await harness.send("get_place_tokens", {"place": "Vans"}))
    assert (page["count"], page["matching"]) == (3, 0)


def labels(net: Net) -> dict[str, str]:
    node, _edge = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    return {each.name: node(each)["label"] for each in net.places}


def test_a_drawing_shows_each_criterion_at_its_place():
    van = van_and_trailer()
    drawn = {name: label.replace("\\n", "\n") for name, label in labels(van).items()}
    assert "\ncompleted: at least 4, at most 9\ncompleted: at most 1 where mark = " in drawn["Delivered"]
    assert "\ncompleted: at most 0 where mark = " in drawn["Returned"] and "completed" not in drawn["To deliver"]
    assert "\ncompleted: at least 10.0" in drawn["Tank"]
    [hold, fuel] = drawn["Trailer"].split("|")[1:]
    assert "completed: at most 0 where is lost" in hold and "completed: at most 2.0" in fuel
    plain = {name: label.replace("\\n", "\n") for name, label in labels(Vans.van(delivered=1, to_deliver=1)).items()}
    assert "completed: at least 4\n" in plain["Delivered"] and "completed: at most 0\n" in plain["To deliver"]
    assert not any("completed" in label for label in labels(van_without_criteria()).values())
    graph = RustworkxGraph.from_net(van)
    assert "completed: at most 1" in RustworkxToGraphviz.dot_source(graph, *RustworkxToGraphviz.activation_coloured_attr_functions(van))


@pytest.mark.parametrize("asks", ["a guard", "a transition function"])
def test_no_function_asked_or_run_by_the_library_asks_a_net_of_its_tree_whether_it_is_completed(asks: str):
    """The program asks it; what a firing carries is read through its tokens (``rules/nets-inside-nets.md`` 20)."""
    nets: list[Net] = []
    met: list[Exception] = []

    def looks(*_args: Any) -> bool:
        try:
            completed(nets[0])
        except Exception as error:
            met.append(error)
        return True

    def run(van: Net) -> int:
        looks()
        return 1

    depot = Vans.depot(Vans.van(delivered=4), park=run if asks == "a transition function" else None,
                       **({"guard": Guards.function(lambda van: looks(), name="looks")} if asks == "a guard" else {}))
    nets.append(depot)
    asyncio.run(NetOperations.fire(depot, "Park", wait=True))
    assert bool(met) is (asks == "a transition function")
