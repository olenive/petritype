"""Quantitative places as a user declares them and reads their level, checked by pyright
beside ``user_code.py``."""

from typing import Optional, Union, assert_type

from petritype import Level, NestedNets, Net, NetOperations, Place, Port, QuantitativePlace, SubnetPlace


def lab() -> Net:
    return NetOperations.build([
        QuantitativePlace("Acid", "real", 3.0),
        QuantitativePlace("Water", "real", capacity=2.0, minimum=0.5, port=True, group="Bench"),
        QuantitativePlace("Bottles", kind="whole", amount=4),
        Place("Notes", str),
    ])


def share_by_room(acid: Level[float], water: Level[float]) -> Optional[dict[str, float]]:
    extent = min(acid.available, 1.0)
    if extent <= 0 or water.room is None or not water.capacity:
        return None
    into_water = min(extent * water.room / water.capacity, water.room)
    return {"extent": extent, "into_water": into_water, "into_air": extent - into_water}


syrup = QuantitativePlace("Syrup", "real", 0.7, absolute_tolerance=0.000001)
assert_type(syrup.absolute_tolerance, Optional[Union[int, float]])

building = NetOperations.build([SubnetPlace("Lab", lab())])
read = NestedNets.level(building, Port("Lab", "Water"))
assert_type(read, Union[Level[int], Level[float]])
assert_type(read.amount, Union[int, float])
assert_type(read.absolute_tolerance, Union[int, float, None])
water: Level[float] = read
half_full = water.capacity is not None and water.amount < water.capacity / 2
share_by_room(water, water)

# A level made by hand states what is present, and whatever else a test is about.
tank = Level[float](amount=1.5, minimum=0.5, capacity=2.0, absolute_tolerance=0.01)
assert_type(tank.available, float)
assert_type(tank.room, Optional[float])
crate = Level(amount=3)
assert_type(crate, Level[int])
assert_type((crate.out, crate.coming, crate.minimum, crate.available), tuple[int, int, int, int])
Level[float](amount=1.5, out=0.0, coming=0.0, minimum=0.0, capacity=None, available=1.5, room=None, reading=None)

Level(capacity=5)  # pyright: ignore[reportCallIssue]
Level(amount=3, room="none")  # pyright: ignore[reportArgumentType]
plain: Level = read  # pyright: ignore[reportAssignmentType]
QuantitativePlace("Acid", "liquid")  # pyright: ignore[reportArgumentType]
QuantitativePlace("Acid", "real", 1.0, 2.0)  # pyright: ignore[reportCallIssue]
QuantitativePlace("Syrup", "real", absolute_tolerance="a little")  # pyright: ignore[reportArgumentType]
