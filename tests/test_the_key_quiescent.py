"""The key ``quiescent`` of a token at a place that holds nets, at the filter of an arc and in
a query (``rules/nets-inside-nets.md`` 24). The net is the scrapyard (``scrapped_cars``)."""

import asyncio
import copy
import pickle
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Filters, Guards, Key, Net, NetOperations, Parameter, Place, Port, Query,
    QuantitativePlace, Results, RunContext, Runner, SubnetPlace, Timings, Transition, TransitionStatuses,
)
from petritype.core.net_components import NestedNets, NetParams
from scrapped_cars import GIVEN_UP, MINUTE, NINE, QUIESCENT, Counted, Gate, Yard, drain, external

MODES = pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=lambda mode: mode.name.lower())


def fails(oil: int) -> int:
    raise ValueError("the pump is broken")


def enabled(net: Net, name: str = "Crush") -> bool:
    return TransitionStatuses.of(net, name).enabling.enabled


def test_a_net_with_an_enabled_transition_is_not_quiescent():
    yard = Yard.yard(Yard.car(oil=1), Yard.car(oil=0))
    assert Yard.quiescent(yard) == [False, True]


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["in flight", "reserved", "between tries", "abandoned"])
async def test_a_firing_under_way_keeps_its_net_from_being_quiescent(what: str):
    gate = Gate()
    car = {
        "in flight": lambda: Yard.car(1, gate),
        "reserved": lambda: Yard.car(1, waits_for_launch=True),
        "between tries": lambda: Yard.car(1, fails, tries=2, wait_between_tries=Timings.after(MINUTE)),
        "abandoned": lambda: Yard.car(1, gate, **GIVEN_UP),
    }[what]()
    yard = Yard.yard(car)
    try:
        if what == "abandoned":
            await Yard.abandoned(car, yard)
        else:
            assert await NetOperations.fire(car, "Drain oil") is not None
        assert not enabled(car, "Drain oil"), "nothing else is enabled in the car"
        assert Yard.quiescent(yard) == [False] and not enabled(yard)
    finally:
        gate.open()


@pytest.mark.asyncio
async def test_the_key_turns_true_as_an_abandoned_function_returns():
    gate = Gate()
    car = Yard.car(1, gate, **GIVEN_UP)
    yard = Yard.yard(car)
    try:
        await Yard.abandoned(car, yard)
        assert Yard.quiescent(yard) == [False] and not enabled(yard)
    finally:
        gate.open()
    await Yard.has_returned(car)
    assert Yard.quiescent(yard) == [False] and not enabled(yard), "its net has not heard the return"
    NetOperations.set_clock_rate(yard, 0)
    assert await NetOperations.step(car) == []
    assert Yard.quiescent(yard) == [True] and enabled(yard)
    await Runner.run_to_completion(RunContext(net=yard))
    assert Yard.crushed(yard) == 1


def test_an_enabled_timed_transition_keeps_its_net_from_being_quiescent():
    due = {"timing": Timings.after(10 * MINUTE)}
    yard = Yard.yard(Yard.car(1, **due), Yard.car(0, **due))
    assert Yard.quiescent(yard) == [False, True]
    assert NetOperations.next_due(yard) == NINE + 10 * MINUTE


def test_a_transition_that_is_switched_off_does_not_count():
    car = Yard.car()
    yard = Yard.yard(car)
    for switch, answer in ((NetOperations.switch_off, True), (NetOperations.switch_on, False), (NetOperations.switch_off, True)):
        switch(car, "Drain oil")
        assert Yard.quiescent(yard) == [answer] and enabled(yard) is answer


@pytest.mark.asyncio
@pytest.mark.parametrize("deeper", [False, True], ids=["the car", "a trailer in the car"])
async def test_an_enabled_transition_in_a_driven_place_does_not_count(deeper: bool):
    gate = Gate()
    worked = Yard.car(1, gate)
    yard = Yard.yard(Yard.trailer_in(worked) if deeper else worked, stepping="passive")
    try:
        assert enabled(worked, "Drain oil") and Yard.quiescent(yard) == [True] and enabled(yard)
        firing = await NetOperations.fire(worked, "Drain oil")
        assert firing is not None
        assert Yard.quiescent(yard) == [False] and not enabled(yard)
    finally:
        gate.open()
    await NetOperations.wait(worked, [firing])
    assert Yard.quiescent(yard) == [True] and enabled(yard)


@pytest.mark.asyncio
async def test_a_passive_place_further_out_does_not_change_the_key():
    """The key is judged from the place in which the token stands and the places deeper down."""
    yard = Yard.yard(Yard.car())
    town = NetOperations.build([Place("Yards", Net, [yard], nested=True, stepping="passive")], exposed=True)
    assert Yard.quiescent(yard) == [False] and not enabled(yard)
    assert Yard.quiescent(town, "Yards") == [True], "the yard's own place is passive"
    await Runner.run_to_completion(RunContext(net=yard))
    assert Yard.crushed(yard) == 1
    town.place("Yards").stepping = "take_turns"
    assert Yard.quiescent(town, "Yards") == [True] and Yard.quiescent(yard) == []


def test_the_key_follows_a_place_that_changes_its_stepping_rule():
    yard = Yard.yard(Yard.car())
    for rule, answer in (("passive", True), ("take_turns", False), ("inner_first", False), ("passive", True)):
        yard.place("Cars").stepping = rule
        assert Yard.quiescent(yard) == [answer] and enabled(yard) is answer
    car = Yard.trailer_in(Yard.car())
    yard = Yard.yard(car)
    assert not enabled(yard)
    for rule, answer in (("passive", True), ("take_turns", False), ("passive", True)):
        car.place("Hitch").stepping = rule
        assert Yard.quiescent(yard) == [answer] and enabled(yard) is answer
    trailer = Yard.trailer_in(Yard.car())
    yard = Yard.yard(Yard.trailer_in(Yard.trailer_in(trailer)))
    for rule, answer in (("take_turns", False), ("passive", True), ("take_turns", False)):
        trailer.place("Hitch").stepping = rule
        assert Yard.quiescent(yard) == [answer] and enabled(yard) is answer


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["a trailer", "a subnet"])
async def test_a_net_deeper_down_counts(where: str):
    worked = Yard.car(1)
    car = Yard.trailer_in(worked) if where == "a trailer" else NetOperations.build(
        [SubnetPlace("Engine", worked, stepping="take_turns")], exposed=True,
    )
    yard = Yard.yard(car)
    assert Yard.quiescent(yard) == [False] and not enabled(yard)
    await NetOperations.fire(worked, "Drain oil")
    assert Yard.quiescent(yard) == [True] and enabled(yard)


class Pair:
    """A token that carries the nets it was made with."""

    def __init__(self, **nets: Net) -> None:
        self.nets = nets

    def __petritype_nets__(self) -> dict[str, Net]:
        return self.nets


@pytest.mark.asyncio
async def test_a_token_that_carries_several_nets_is_quiescent_when_all_are():
    worked = Yard.car(1)
    yard = Yard.yard(Pair(left=Yard.car(0), right=worked), Pair(), type=Pair)
    assert Yard.quiescent(yard) == [False, True]
    await NetOperations.fire(worked, "Drain oil")
    assert Yard.quiescent(yard) == [True, True]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["left to the net", "by name", "step", "sequential run", "concurrent run"])
async def test_a_transition_takes_the_oldest_quiescent_token(how: str):
    gate, taken, crushed = Gate(), [], asyncio.Event()

    def crush(car: Net) -> Results:
        taken.append(car.net_id)
        crushed.set()
        return Results(scrap=1)

    older, younger = Yard.car(1, gate), Yard.car(0)
    yard = Yard.yard(older, younger, crush=crush)
    firing = await NetOperations.fire(older, "Drain oil")
    assert firing is not None
    run = None

    async def crushes() -> None:
        if how == "left to the net":
            await NetOperations.fire(yard)
        elif how == "by name":
            await NetOperations.fire(yard, "Crush")
        elif how == "step":
            await NetOperations.step(yard)
        else:
            await crushed.wait()

    try:
        if how.endswith("run"):
            mode = ExecutionMode.SEQUENTIAL if how.startswith("sequential") else ExecutionMode.CONCURRENT
            run = asyncio.ensure_future(Runner.run(RunContext(net=yard, mode=mode)))
        await crushes()
        assert taken == [younger.net_id] and Yard.quiescent(yard) == [False]
    finally:
        gate.open()
    if run is not None:
        assert (await run).counts.launched == 2
    else:
        await NetOperations.wait(older, [firing])
        await crushes()
    assert taken == [younger.net_id, older.net_id]


@pytest.mark.counts_calls
@pytest.mark.asyncio
async def test_the_key_is_not_worked_out_where_nothing_reads_it():
    guard = Counted()
    yard = Yard.yard(Yard.car(1, guard=Guards.function(guard, name="willing")), filter=None)
    TransitionStatuses.of_net(yard)
    Query.matches(yard)
    assert guard.asked() == 0
    assert len(await NetOperations.step(yard)) == 1 and Yard.crushed(yard) == 1
    assert guard.asked() == 0


@pytest.mark.counts_calls
@pytest.mark.parametrize(("filter", "accepts"), [
    (Filters.present("quiescent"), True), (Filters.absent("quiescent"), False), (Filters.one_of("quiescent", [True, False]), True),
], ids=["present", "absent", "either"])
def test_a_filter_that_takes_or_refuses_both_values_does_not_work_the_key_out(filter: Any, accepts: bool):
    guard = Counted()
    yard = Yard.yard(Yard.car(1, guard=Guards.function(guard, name="willing")), filter=filter)
    assert enabled(yard) is accepts and guard.asked() == 0
    shed = Yard.yard(Yard.car(1, guard=Guards.function(guard, name="willing")), filter=None)
    assert len(Query.matches(shed, filter, places=["Cars"])) == accepts and guard.asked() == 0


def test_a_query_reads_the_key_at_any_place_that_holds_nets():
    yard = Yard.yard(Yard.car(1), Yard.car(0), more=(
        Place("Shed", Net, [Yard.car(0)], nested=True), Place("Labels", int, [7]),
    ))
    assert [(match.place, match.token) for match in Query.matches(yard, QUIESCENT)] == [
        ("Cars", yard.place("Cars").tokens[1]), ("Shed", yard.place("Shed").tokens[0]),
    ]
    assert Yard.quiescent(yard, "Shed") == [True]
    assert Query.distinct(yard, "quiescent") == [False, True]
    assert Query.distinct(yard, "quiescent", places=["Shed"]) == [True]
    assert Query.distinct(yard, "quiescent", places=["Labels"]) == []
    assert [match.place for match in Query.matches(yard, Filters.present("quiescent"))] == ["Cars", "Cars", "Shed"]
    assert Query.matches(yard, Filters.absent("quiescent"), places=["Cars"]) == []


@pytest.mark.counts_calls
@pytest.mark.asyncio
async def test_a_key_that_rests_on_external_state_is_asked_again_in_each_piece_of_work():
    valve = Counted(True)
    yard = Yard.yard(Yard.car(1, **external(valve)))
    assert not enabled(yard) and valve.asked() == 1
    TransitionStatuses.of_net(yard)
    assert valve.asked() == 1, "a report of the state is one piece of work"
    assert not enabled(yard)
    valve.says = False  # nothing in the net changes
    assert enabled(yard) and valve.asked() == 2
    valve.says = True
    assert not enabled(yard) and valve.asked() == 1
    assert Yard.quiescent(yard) == [False] and valve.asked() == 2, "each query is a reading of its own"
    valve.says = False
    yard.place("Cars").stepping = "inner_first"
    assert await NetOperations.fire(yard) is not None
    assert Yard.crushed(yard) == 1 and valve.asked() == 1, "the car's own choice and the key are one piece of work"


@pytest.mark.counts_calls
@pytest.mark.asyncio
@pytest.mark.parametrize("rule", ["inner_first", "take_turns", "outer_first"])
@MODES
async def test_a_round_asks_a_function_that_reads_external_state_once(rule: Any, mode: ExecutionMode):
    """The round that finds nothing to launch, and the end that reads it, ask the car's guard once,
    whichever of the car and the yard comes first."""
    valve = Counted(True)
    yard = Yard.yard(
        Yard.car(1, **external(valve)), stepping=rule,
        filter=Filters.all_of(Filters.equal("quiescent", True), Filters.function(lambda car: False, name="never")),
    )
    NetOperations.switch_off(yard.place("Cars").tokens[0], "Drain oil")
    await Runner.run(RunContext(net=yard, mode=mode))
    assert valve.asked() == 0
    NetOperations.switch_on(yard.place("Cars").tokens[0], "Drain oil")
    valve.says = False
    summary = await Runner.run(RunContext(net=yard, mode=mode))
    assert summary.counts.launched == 0 and valve.asked() == 1


@pytest.mark.counts_calls
def test_the_guard_of_the_transition_itself_is_not_asked_again_for_external_state_inside():
    """``Crush`` is not marked, so its own guard is asked again only where the car it is handed changes."""
    valve, own = Counted(False), Counted(True)
    yard = Yard.yard(Yard.car(1, **external(valve)), guard=Guards.function(lambda car: own(1), name="wanted"))
    for _ in range(3):
        assert enabled(yard)
    assert valve.asked() == 3 and own.asked() == 1


def test_a_timed_transition_follows_a_key_that_rests_on_external_state():
    valve = Counted(True)
    yard = Yard.yard(Yard.car(1, **external(valve)), timing=Timings.after(MINUTE))
    assert TransitionStatuses.of(yard, "Crush").due is None
    valve.says = False
    assert TransitionStatuses.of(yard, "Crush").due == NINE + MINUTE
    valve.says = True
    assert TransitionStatuses.of_net(yard)["Crush"].due is None


def test_an_enabling_degree_follows_a_key_that_rests_on_external_state():
    """The first car's key rests on nothing outside; the count goes on to the second, whose key does."""
    valve = Counted(False)
    yard = Yard.yard(Yard.car(0), Yard.car(1, **external(valve)), auto_concurrency=2)
    degree = lambda: TransitionStatuses.of(yard, "Crush").enabling.enabling_degree  # noqa: E731
    assert degree() == 2
    valve.says = True
    assert degree() == 1
    valve.says = False
    assert degree() == 2


def test_a_timed_transition_follows_the_stepping_rule_of_a_place():
    yard = Yard.yard(Yard.car(), timing=Timings.after(MINUTE))
    NetOperations.switch_off(yard, "Crush")
    NetOperations.switch_on(yard, "Crush")
    assert NetOperations.next_due(yard) is None
    yard.place("Cars").stepping = "passive"
    assert NetOperations.next_due(yard) == NINE + MINUTE
    yard.place("Cars").stepping = "take_turns"
    assert NetOperations.next_due(yard) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [False, True], ids=["alone", "with a second transition enabled"])
@MODES
async def test_a_function_that_fails_inside_makes_the_key_false(second: bool, mode: ExecutionMode):
    error = ValueError("the clock on the wall is broken")
    more = (Place("Radio", int, [1]), Transition(
        "Remove radio", drain, inline=True, inputs=[Arcs.take("oil", "Radio")], outputs=[Arcs.output("drained", "Drained")],
    )) if second else ()
    yard = Yard.yard(Yard.car(1, drain, *more, guard=Guards.function(Counted(error), name="willing")))
    assert Yard.quiescent(yard) == [False]
    status = TransitionStatuses.of_net(yard)["Crush"]
    assert not status.enabling.enabled and not status.enabling_failed
    with pytest.raises(ValueError) as raised:
        await Runner.run(RunContext(net=yard, mode=mode))
    assert raised.value is error


@pytest.mark.counts_calls
def test_a_function_that_failed_inside_is_asked_again_in_the_next_piece_of_work():
    guard, own = Counted(ValueError("the clock on the wall is broken")), Counted(True)
    yard = Yard.yard(Yard.car(0), Yard.car(1, guard=Guards.function(guard, name="willing")), filter=Filters.all_of(
        Filters.equal("quiescent", True), Filters.function(lambda car: own(1) and len(car.place("Oil").tokens) > 0, name="has oil"),
    ))
    for _ in range(2):
        assert not enabled(yard) and guard.asked() == 1
    assert own.asked() == 1, "the yard's own functions answered, and stand"
    guard.says = False
    assert enabled(yard)


@pytest.mark.asyncio
async def test_the_key_joins_with_other_filters():
    keys = {"plate": Key(kind=int, function=lambda car: car.params["plate"])}
    cars = [Yard.car(oil, params={"plate": plate}) for oil, plate in ((1, 1), (0, 1), (0, 2))]
    yard = Yard.yard(*cars, keys=keys, filter=Filters.all_of(Filters.equal("plate", 2), Filters.equal("quiescent", True)))
    assert await NetOperations.fire(yard, "Crush") is not None
    assert list(yard.place("Cars").tokens) == cars[:2]

    cars = [Yard.car(0), Yard.car(1)]
    yard = Yard.yard(*cars, filter=Filters.not_equal("quiescent", True))
    await NetOperations.fire(yard, "Crush")
    assert list(yard.place("Cars").tokens) == cars[:1]

    cars = [Yard.car(0), Yard.car(1)]
    yard = Yard.yard(*cars, filter=Filters.equal("quiescent", Parameter("finished")), params={"finished": True})
    assert enabled(yard)
    NetParams.set(yard, "finished", False)
    await NetOperations.fire(yard, "Crush")
    assert list(yard.place("Cars").tokens) == cars[:1]


@pytest.mark.asyncio
async def test_the_key_follows_every_change_that_moves_no_token():
    """What the other tests of this file do not change: a reservation made and cancelled, a try
    that is waited for, a parameter, and the number of a quantitative place."""
    car = Yard.car(1, waits_for_launch=True)
    yard = Yard.yard(car)
    NetOperations.check_kept_answers(yard)
    NetOperations.switch_off(car, "Drain oil")
    assert enabled(yard)
    NetOperations.switch_on(car, "Drain oil")
    reserved = await NetOperations.fire(car, "Drain oil")
    assert reserved is not None
    NetOperations.switch_off(car, "Drain oil")
    assert not enabled(yard) and Yard.quiescent(yard) == [False]
    await NetOperations.cancel(car, firing=reserved.id)
    assert enabled(yard) and Yard.quiescent(yard) == [True]

    car = Yard.car(1, fails, tries=2, wait_between_tries=Timings.after(MINUTE), switched_off_when_failed=True)
    yard = Yard.yard(car)
    NetOperations.check_kept_answers(yard)
    firing = await NetOperations.fire(car, "Drain oil")
    assert firing is not None and firing.outcome is None and not enabled(yard)
    await NetOperations.cancel(car, firing=firing.id)
    assert Yard.quiescent(yard) == [False]
    NetOperations.switch_off(car, "Drain oil")
    assert enabled(yard) and Yard.quiescent(yard) == [True]

    car = NetOperations.build([
        Place("Oil", int, [1]), Place("Drained", int), QuantitativePlace("Can", "whole", 0),
        Transition("Drain oil", drain, inline=True, inputs=[Arcs.take("oil", "Oil"), Arcs.take("can", "Can", amount=5)],
                   outputs=[Arcs.output("drained", "Drained")],
                   guard=Guards.function(lambda oil, open: open, name="is open")),
    ], params={"open": False}, exposed=True)
    yard = Yard.yard(car)
    NetOperations.check_kept_answers(yard)
    assert enabled(yard)
    NetParams.set(car, "open", True)
    assert enabled(yard) and Yard.quiescent(yard) == [True]
    NestedNets.add_amount(car, "Can", 5)
    assert not enabled(yard) and Yard.quiescent(yard) == [False]
    NetParams.set(car, "open", False)
    assert enabled(yard) and Yard.quiescent(yard) == [True]
    NetParams.set(car, "open", True)
    NestedNets.remove_amount(car, "Can", 1)
    assert enabled(yard) and Yard.quiescent(yard) == [True]


@pytest.mark.asyncio
async def test_an_arc_on_a_port_of_a_subnet_reads_the_key():
    """The arc is of the net around the subnet, and what it keeps follows the car as well, a guard
    that reads external state among what it follows."""
    valve = Counted(True)
    car = Yard.car(1, **external(valve))
    lot = NetOperations.build([Place("Cars", Net, [car], nested=True, port=True, stepping="take_turns")], exposed=True)
    yard = NetOperations.build([
        SubnetPlace("Lot", lot, stepping="take_turns"), Place("Scrap", int),
        Transition("Crush", lambda car: 1, inline=True, inputs=[Arcs.take("car", Port("Lot", "Cars"), filter=QUIESCENT)],
                   outputs=[Arcs.output("scrap", "Scrap")]),
    ], exposed=True, clock=Clock.simulated(NINE))
    assert not enabled(yard)
    lot.place("Cars").stepping = "passive"
    assert enabled(yard)
    lot.place("Cars").stepping = "take_turns"
    assert not enabled(yard)
    for says in (False, True):
        valve.says = says
        assert enabled(yard) is not says
        NetOperations.switch_off(yard, "Crush")  # so that nothing is kept of it
        NetOperations.switch_on(yard, "Crush")
        valve.says = not says
        assert enabled(yard) is says
    valve.says = True
    await NetOperations.fire(car, "Drain oil")
    assert enabled(yard)


@pytest.mark.asyncio
async def test_a_copy_and_a_pickle_work_the_key_out_for_themselves():
    yard = Yard.yard(Yard.car())
    assert not enabled(yard)
    for other in (copy.deepcopy(yard), pickle.loads(pickle.dumps(simple()))):
        assert not enabled(other)
        await NetOperations.fire(other.place("Cars").tokens[0], "Drain oil")
        assert enabled(other)
    assert not enabled(yard)


def crush(car: Net) -> int:
    return 1


def simple() -> Net:
    return NetOperations.build([
        Place("Cars", Net, [Yard.car()], nested=True, stepping="take_turns"), Place("Scrap", int),
        Transition("Crush", crush, inline=True, inputs=[Arcs.take("car", "Cars", filter=QUIESCENT)], outputs=[Arcs.output("scrap", "Scrap")]),
    ], exposed=True, clock=Clock.simulated(NINE))
