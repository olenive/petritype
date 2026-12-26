"""Amounts added to a quantitative place, removed from it and set from outside a firing, and
what an observer is told of them, checked by pyright beside ``quantitative_places.py``."""

from typing import Optional, Union, assert_type

from petritype import Added, Level, NestedNets, NetOperations, Port, QuantitativePlace, Removed, SubnetPlace

building = NetOperations.build([
    QuantitativePlace("Bottles", "whole", 4),
    SubnetPlace("Lab", NetOperations.build([QuantitativePlace("Water", "real", 1.0, port=True)])),
], exposed=True, record_events=True)
assert_type(NestedNets.add_amount(building, "Bottles", 2), None)
NestedNets.remove_amount(building, Port("Lab", "Water"), 0.5)
NestedNets.set_amount(building, Port("Lab", "Water"), amount=1)

for event in building.drain_events():
    if isinstance(event, (Added, Removed)):
        assert_type(event.token_id, Optional[int])
        assert_type(event.amount, Union[int, float, None])
        assert_type(event.level, Union[Level[int], Level[float], None])

NestedNets.add_amount(building, "Bottles", "two")  # pyright: ignore[reportArgumentType]
NestedNets.set_amount(building, "Bottles")  # pyright: ignore[reportCallIssue]
