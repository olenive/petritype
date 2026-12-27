"""User-style code for a binding function that gives amounts and reads the limits of its arcs, checked by
``just typecheck`` and run once by the unit tests: ``AmountArc`` with ``at_least`` and ``at_most``."""

from typing import Optional

from typing_extensions import assert_type

from petritype import (
    AmountArc, Arcs, BindingFunctions, Guards, Level, NetOperations, Parameter, QuantitativePlace, Transition,
)


def share_by_room(acid: AmountArc[float], water: AmountArc[float]) -> Optional[dict[str, float]]:
    assert_type(acid.at_least, float)
    assert_type(acid.at_most, Optional[float])
    extent = acid.level.available if acid.at_most is None else min(acid.level.available, acid.at_most)
    if extent <= max(acid.at_least, 0.0) or water.level.room is None or water.level.capacity is None:
        return None
    into_water = min(extent * water.level.room / water.level.capacity, water.level.room)
    return {"extent": extent, "into_water": into_water, "into_air": extent - into_water}


def not_a_drop(extent: float, acid: AmountArc[float]) -> bool:
    return extent > 0.01 and acid.arc_amount == extent


react = NetOperations.build([
    QuantitativePlace("Acid", "real", 3.0), QuantitativePlace("Dissolved", "real", capacity=2.0),
    QuantitativePlace("Escaped", "real"),
    Transition(
        "React", None, binding_function=BindingFunctions.function(share_by_room), guard=Guards.function(not_a_drop),
        inputs=[Arcs.take("acid", "Acid", amount="extent", at_most=Parameter("most"))],
        outputs=[Arcs.output("water", "Dissolved", amount="into_water", at_most=2.0),
                 Arcs.output("air", "Escaped", amount="into_air", at_least=0.0)],
    ),
], params={"most": 1.0})

assert share_by_room(
    AmountArc[float](level=Level[float](amount=3.0), at_most=1.0), AmountArc[float](level=Level[float](amount=0.0, capacity=2.0)),
) == {"extent": 1.0, "into_water": 1.0, "into_air": 0.0}
in_bottles: AmountArc[int] = AmountArc(level=Level(amount=3), at_least=1, at_most=2)
Arcs.take("acid", "Acid", amount="extent", at_most="1.0")  # pyright: ignore[reportArgumentType]
