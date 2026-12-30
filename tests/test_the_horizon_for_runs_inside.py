"""The outermost net sets how far a run asked of a net inside it may move the clock of the
tree, the horizon: to any instant, unless the net says otherwise; up to an instant; or not at
all (rules/time.md 25). It is the net's, not its clock's. What a run does with it is in
``test_a_run_of_a_net_inside_moves_the_clock.py``; the letters are of the cases that both
libraries are tested by."""

import asyncio
import copy
import datetime
import pickle
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, FiringInfo, HorizonForRunsInside, NestedNets, Net, NetJson, NetOperations, Place, ReadOnlyError,
    SubnetPlace, Templates, Transition,
)

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
ANY, UP_TO, NOT_AT_ALL = (
    HorizonForRunsInside.to_any_instant(), HorizonForRunsInside.up_to(NINE + 5 * MINUTE), HorizonForRunsInside.not_at_all(),
)


def a_car(**build: Any) -> Net:
    return NetOperations.build([Place("Oil", int, [1])], exposed=True, **build)


def a_yard(car: Net, **build: Any) -> Net:
    return NetOperations.build(
        [Place("Cars", Net, [car], nested=True)], exposed=True, **{"clock": Clock.simulated(NINE), **build},
    )


def horizon(net: Net) -> HorizonForRunsInside:
    return NetOperations.horizon_for_runs_inside(net)


def test_b1_it_is_to_any_instant_unless_the_net_says_otherwise():
    assert horizon(a_yard(a_car())) == ANY == HorizonForRunsInside()


@pytest.mark.parametrize("setting", [ANY, UP_TO, NOT_AT_ALL], ids=lambda setting: setting.kind)
@pytest.mark.parametrize("clock", [Clock.real(), Clock.simulated(NINE), Clock.simulated(NINE, rate=1)])
def test_it_is_declared_as_the_net_is_built_or_set_while_the_net_lives(clock: Clock, setting: HorizonForRunsInside):
    assert horizon(a_yard(a_car(), clock=clock, horizon_for_runs_inside=setting)) == setting
    yard = a_yard(a_car(), clock=clock, horizon_for_runs_inside=UP_TO)
    NetOperations.set_horizon_for_runs_inside(yard, setting)
    assert horizon(yard) == setting


def test_a_setting_has_an_instant_where_it_goes_up_to_one_and_nowhere_else():
    assert UP_TO.instant == NINE + 5 * MINUTE and ANY.instant is None and NOT_AT_ALL.instant is None
    with pytest.raises(ValueError, match="aware datetime"):
        HorizonForRunsInside.up_to(datetime.datetime(2026, 12, 12, 9))
    with pytest.raises(ValueError, match="aware datetime"):
        HorizonForRunsInside.up_to("09:05")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="give it the instant"):
        HorizonForRunsInside(kind="up_to")
    for kind in ("to_any_instant", "not_at_all"):
        with pytest.raises(ValueError, match="has no instant"):
            HorizonForRunsInside(kind=kind, instant=NINE)


def test_anything_else_is_refused_and_changes_nothing():
    said = (
        r"a net's horizon for runs inside is a HorizonForRunsInside \(HorizonForRunsInside.to_any_instant\(\), "
        r"HorizonForRunsInside.up_to\(...\), HorizonForRunsInside.not_at_all\(\)\), not str"
    )
    yard = a_yard(a_car(), horizon_for_runs_inside=UP_TO)
    with pytest.raises(TypeError, match=said):
        NetOperations.set_horizon_for_runs_inside(yard, "not at all")  # type: ignore[arg-type]
    assert horizon(yard) == UP_TO
    with pytest.raises(TypeError, match=said):
        a_yard(a_car(), horizon_for_runs_inside="not at all")


@pytest.mark.parametrize("how", ["carried by a token", "a subnet"])
def test_b9_it_is_neither_set_nor_read_at_a_net_inside(how: str):
    car = a_car()
    yard = a_yard(car, horizon_for_runs_inside=UP_TO) if how == "carried by a token" else NetOperations.build(
        [SubnetPlace("Car", car)], horizon_for_runs_inside=UP_TO,
    )
    refused = {}
    for asked, act in {
        "rate": lambda: NetOperations.set_clock_rate(car, 1),
        "setting": lambda: NetOperations.set_horizon_for_runs_inside(car, NOT_AT_ALL),
        "reading": lambda: horizon(car),
    }.items():
        with pytest.raises(ValueError) as refusal:
            act()
        refused[asked] = str(refusal.value)
    after = refused["rate"].removeprefix("setting the clock's rate")
    assert after.endswith(
        "is refused: the net is inside another and goes by the clock of the outermost net, which is moved through that net"
    )
    assert refused["setting"] == "setting how far a run of a net inside may move the clock" + after
    assert refused["reading"] == "reading how far a run of a net inside may move the clock" + after
    assert horizon(yard) == UP_TO


def test_b10_the_net_keeps_it_when_it_is_given_another_clock():
    yard = a_yard(a_car(), horizon_for_runs_inside=UP_TO)
    NetOperations.set_clock(yard, Clock.simulated(NINE + MINUTE))
    assert horizon(yard) == UP_TO


def test_b11_a_save_holds_none_and_a_restored_net_has_what_its_template_declares():
    def the_car(declared: Optional[HorizonForRunsInside]) -> Net:
        return a_car(horizon_for_runs_inside=declared)

    for declared, restored in ((None, ANY), (NOT_AT_ALL, NOT_AT_ALL)):
        Templates.register("Car", lambda declared=declared: the_car(declared))
        try:
            net = Templates.build("Car")
            before = NetJson.save(net)
            NetOperations.set_horizon_for_runs_inside(net, UP_TO)
            saved = NetJson.save(net)
            assert saved == before
            assert horizon(NetJson.restore(saved)) == restored
            NetJson.load_into(net, saved)
            assert horizon(net) == UP_TO, "the net that lives keeps its own, as it keeps its clock"
        finally:
            Templates.forget("Car")


@pytest.mark.parametrize(
    "copied", [NestedNets.duplicate, copy.deepcopy, lambda net: pickle.loads(pickle.dumps(net))],
    ids=["duplicated", "copied", "pickled"],
)
def test_b11_a_duplicate_has_that_of_the_net_as_it_has_a_copy_of_its_clock(copied: Any):
    yard = a_yard(a_car(), horizon_for_runs_inside=NOT_AT_ALL)
    another = copied(yard)
    assert horizon(another) == NOT_AT_ALL and NetOperations.now(another) == NINE
    assert horizon(copied(yard.place("Cars").tokens[0])) == ANY, "a net inside has none to give"


def test_b12_a_net_taken_out_of_its_tree_has_the_setting_to_any_instant():
    car = a_car(horizon_for_runs_inside=UP_TO)
    assert horizon(car) == UP_TO
    yard = a_yard(car, horizon_for_runs_inside=NOT_AT_ALL)
    NestedNets.take(yard, "Cars")
    assert horizon(car) == ANY and horizon(yard) == NOT_AT_ALL


def test_a_net_that_was_a_subnet_or_deep_inside_has_none_of_its_own_left():
    deep = a_car(horizon_for_runs_inside=UP_TO)
    middle = a_yard(deep, horizon_for_runs_inside=UP_TO)
    outermost = NetOperations.build([SubnetPlace("Yard", middle)], exposed=True, horizon_for_runs_inside=NOT_AT_ALL)
    NestedNets.take(middle, "Cars")
    assert horizon(deep) == ANY and horizon(outermost) == NOT_AT_ALL


def test_a_duplicate_of_a_subnet_has_nothing_of_the_horizon_that_was_built_into_it():
    subnet = a_car(horizon_for_runs_inside=UP_TO)
    outermost = NetOperations.build([SubnetPlace("Car", subnet)], horizon_for_runs_inside=NOT_AT_ALL)
    assert horizon(NestedNets.duplicate(subnet)) == ANY and horizon(outermost) == NOT_AT_ALL


def test_a_transition_function_does_not_set_it():
    refused: list[type] = []

    def sets(x: int, firing: FiringInfo) -> int:
        try:
            NetOperations.set_horizon_for_runs_inside(net, NOT_AT_ALL)
        except ReadOnlyError as error:
            refused.append(type(error))
        return x

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Set", sets, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], horizon_for_runs_inside=UP_TO)
    firing = asyncio.run(NetOperations.fire(net, "Set"))
    assert refused == [ReadOnlyError] and horizon(net) == UP_TO
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed, "as any change it asks for"
