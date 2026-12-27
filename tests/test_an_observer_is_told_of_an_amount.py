"""What an observer is told of a write to a quantitative place: ``AmountAdded`` and
``AmountRemoved``, with the ``amount`` and the place's ``level`` as the change left it.
A set is what was present removed and the number set added, told once both are done."""

import pytest

from petritype import (
    Added, AmountAdded, AmountRemoved, Level, NestedNets, Net, NetOperations, Nested, PathStep, Place, Port,
    QuantitativePlace, Removed, SubnetPlace,
)
from petritype.core.events import Resynced
from petritype.core.quantities import QuantityHolds


def cellar() -> Net:
    return NetOperations.build([
        QuantitativePlace("Keg", "real", 1.5, capacity=2.0, port=True), QuantitativePlace("Till", "whole", 20),
        Place("Orders", str, ["ale"]),
    ], exposed=True, record_events=True)


def test_an_amount_added_and_one_removed_are_told_with_the_level_they_left():
    net = cellar()
    NestedNets.add_amount(net, "Keg", 0.25)
    after = NestedNets.level(net, "Keg")
    NestedNets.remove_amount(net, "Till", 5)
    assert net.drain_events() == [
        AmountAdded("Keg", amount=0.25, level=after), AmountRemoved("Till", amount=5, level=NestedNets.level(net, "Till")),
    ]
    assert after.amount == 1.75


def test_a_set_is_what_was_present_removed_and_the_number_added():
    net = cellar()
    NestedNets.set_amount(net, "Till", 8)
    level = Level(amount=8)
    assert net.drain_events() == [AmountRemoved("Till", amount=20, level=level), AmountAdded("Till", amount=8, level=level)]


def test_a_set_is_told_in_the_same_two_events_where_nothing_was_there_and_where_nothing_changes():
    net = cellar()
    for number in (0, 0, 3):
        NestedNets.set_amount(net, "Till", number)
    assert [(type(each), each.amount) for each in net.drain_events()] == [
        (AmountRemoved, 20), (AmountAdded, 0), (AmountRemoved, 0), (AmountAdded, 0), (AmountRemoved, 0), (AmountAdded, 3),
    ]


def test_an_int_given_at_a_real_place_is_told_and_kept_as_the_float_it_is():
    net = NetOperations.build([QuantitativePlace("Vat", "real")], exposed=True, record_events=True)
    NestedNets.add_amount(net, "Vat", 2)
    NestedNets.remove_amount(net, "Vat", 1)
    NestedNets.set_amount(net, "Vat", 3)
    assert [type(each.amount) for each in net.drain_events()] == [float] * 4
    assert type(net.place_named("Vat")._number) is float


def test_what_was_present_leaves_out_what_firings_took():
    net = cellar()
    net.place_named("Till")._holds = {(0, 1): QuantityHolds.of_firing("whole", take=6)}
    NestedNets.set_amount(net, "Till", 8)
    level = Level(amount=8, out=6)
    assert net.drain_events() == [AmountRemoved("Till", amount=14, level=level), AmountAdded("Till", amount=8, level=level)]


def test_the_number_told_of_a_set_is_the_one_the_place_keeps():
    net = NetOperations.build([QuantitativePlace("Vat", "real", capacity=2.0, absolute_tolerance=0.1)], exposed=True, record_events=True)
    NestedNets.set_amount(net, "Vat", 2.05)
    assert [each.amount for each in net.drain_events()] == [0.0, 2.0]


def test_an_observer_called_within_the_write_finds_the_net_changed_whole():
    net, seen = cellar(), []
    NetOperations.observe(net, lambda event, path, told: seen.append((event.amount, NestedNets.level(told, event.place) == event.level)))
    NestedNets.set_amount(net, "Till", 8)
    assert seen == [(20, True), (8, True)]


def test_an_observer_that_fails_leaves_the_write_whole():
    net = cellar()

    def fails(event, path, told) -> None:
        raise RuntimeError("no paper")

    NetOperations.observe(net, fails, stop_on_failure=True)
    with pytest.raises(RuntimeError, match="no paper"):
        NestedNets.set_amount(net, "Till", 8)
    assert NestedNets.level(net, "Till").amount == 8


def test_a_port_is_told_by_the_net_it_was_written_through_under_its_pair():
    net = NetOperations.build([SubnetPlace("Cellar", cellar())], exposed=True, record_events=True)
    keg = Port("Cellar", "Keg")
    NestedNets.add_amount(net, keg, 0.25)
    assert net.drain_events() == [AmountAdded(keg, amount=0.25, level=NestedNets.level(net, keg))]
    inner = net.subnet("Cellar")
    NestedNets.remove_amount(inner, "Keg", 0.25)
    [told] = net.drain_events()
    assert isinstance(told, Nested) and told.path == (PathStep("Cellar"),)
    assert told.event == AmountRemoved("Keg", amount=0.25, level=NestedNets.level(inner, "Keg"))


def test_a_net_that_arrives_changed_is_told_with_its_numbers():
    net = NetOperations.build([Place("Cellars", Net, nested=True)], exposed=True, record_events=True)
    inner = cellar()
    NestedNets.remove_amount(inner, "Till", 5)
    [token] = NestedNets.put(net, "Cellars", [inner])
    added, *inside = net.drain_events()
    assert added == Added("Cellars", token)
    assert [each.event for each in inside] == [
        AmountAdded("Keg", amount=1.5, level=Level[float](amount=1.5, capacity=2.0)),
        AmountAdded("Till", amount=15, level=Level(amount=15)),
        Added("Orders", 1),
    ]


def test_a_net_that_arrives_again_changed_is_told_to_be_read_again():
    net = NetOperations.build([Place("Cellars", Net, nested=True)], exposed=True, record_events=True)
    inner = cellar()
    NestedNets.remove_amount(inner, "Till", 5)
    NestedNets.put(net, "Cellars", [inner])
    net.drain_events()
    NestedNets.take(net, "Cellars")
    NestedNets.remove_amount(inner, "Till", 5)
    net.drain_events()
    NestedNets.put(net, "Cellars", [inner])
    assert [each.event for each in net.drain_events()[1:]] == [Resynced("Keg"), Resynced("Till"), Resynced("Orders")]


def test_a_token_is_told_in_events_of_its_own_with_its_id():
    net = cellar()
    [token] = NestedNets.put(net, "Orders", ["stout"])
    NestedNets.remove(net, "Orders", token)
    assert net.drain_events() == [Added("Orders", token), Removed("Orders", token)]
    for made in (Added, Removed):
        with pytest.raises(TypeError):
            made("Till")
        with pytest.raises(TypeError):
            made("Till", 1, amount=5)
    assert repr(Added("Orders", 3)) == "Added(place='Orders', token_id=3, firing=None)"
