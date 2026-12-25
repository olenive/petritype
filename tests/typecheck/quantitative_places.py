"""Quantitative places as a user declares them and reads their level, checked by pyright
beside ``user_code.py``."""

from typing import Optional

from petritype import Level, NestedNets, Net, NetOperations, Place, Port, QuantitativePlace, SubnetPlace


def lab() -> Net:
    return NetOperations.build([
        QuantitativePlace("Acid", "real", 3.0),
        QuantitativePlace("Water", "real", capacity=2.0, minimum=0.5, port=True, group="Bench"),
        QuantitativePlace("Bottles", kind="whole", amount=4),
        Place("Notes", str),
    ])


def share_by_room(acid: Level, water: Level) -> Optional[dict[str, float]]:
    extent = min(acid.available, 1.0)
    if extent <= 0:
        return None
    into_water = min(extent * water.room / water.capacity, water.room)
    return {"extent": extent, "into_water": into_water, "into_air": extent - into_water}


building = NetOperations.build([SubnetPlace("Lab", lab())])
water: Level = NestedNets.level(building, Port("Lab", "Water"))
half_full = water.capacity is not None and water.amount < water.capacity / 2

QuantitativePlace("Acid", "liquid")  # pyright: ignore[reportArgumentType]
QuantitativePlace("Acid", "real", 1.0, 2.0)  # pyright: ignore[reportCallIssue]
