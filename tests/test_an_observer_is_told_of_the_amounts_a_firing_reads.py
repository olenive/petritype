"""An event of a firing that reads an amount tells it beside what the firing takes and puts, with the
place's level as the event left it; a survey, which holds nothing, is not told."""

from typing import Any

import pytest

from petritype import Arcs, Failed, Landed, Launched, Level, Net, NetOperations, QuantitativePlace, Reserved, Transition
from petritype.core.events import FiringAmount

pytestmark = pytest.mark.asyncio


def nothing(**_: Any) -> None:
    return None


def fails(**_: Any) -> None:
    raise RuntimeError("the gauge is broken")


def pumping(function: Any = nothing, **declared: Any) -> Net:
    return NetOperations.build([
        QuantitativePlace("Vat", "whole", 9), QuantitativePlace("Keg", "whole", 4), QuantitativePlace("Tank", "whole", capacity=9),
        Transition("Pour", function, inline=True, **declared, inputs=[
            Arcs.read("low", "Keg", amount=3), Arcs.read("rest", "Vat", amount="all"), Arcs.take("syrup", "Vat", amount=2),
            Arcs.read("gauge", "Vat", amount=5), Arcs.inhibit("full", "Tank", amount=9),
        ], outputs=[Arcs.output("mix", "Tank", amount=2)]),
    ], record_events=True)


def told(vat: Level, keg: Level, tank: Level) -> tuple[FiringAmount, ...]:
    """What it takes, what it reads and what it puts, each in the order declared."""
    return (
        FiringAmount("syrup", "Vat", "take", 2, vat), FiringAmount("low", "Keg", "read", 3, keg),
        FiringAmount("gauge", "Vat", "read", 5, vat), FiringAmount("mix", "Tank", "put", 2, tank),
    )


HELD = told(Level(amount=7, out=2, reading=5), Level(amount=4, reading=3), Level(amount=0, coming=2, capacity=9))


async def test_a_launch_and_a_landing_tell_what_the_firing_reads():
    net = pumping()
    await NetOperations.fire(net, "Pour")
    launched, landed = net.drain_events()
    assert isinstance(launched, Launched) and launched.amounts == HELD
    assert isinstance(landed, Landed) and landed.amounts == told(Level(amount=7), Level(amount=4), Level(amount=2, capacity=9))


async def test_a_failure_tells_the_level_with_the_read_gone():
    net = pumping(fails, switched_off_when_failed=False)
    await NetOperations.fire(net, "Pour")
    failed = [event for event in net.drain_events() if isinstance(event, Failed)]
    assert [event.amounts for event in failed] == [told(Level(amount=9), Level(amount=4), Level(amount=0, capacity=9))]


async def test_a_reservation_tells_what_the_firing_reads_from_then_on():
    net = pumping(waits_for_launch=True)
    await NetOperations.fire(net, "Pour")
    [reserved] = net.drain_events()
    assert isinstance(reserved, Reserved) and reserved.amounts == HELD


async def test_a_firing_that_only_surveys_moves_and_holds_nothing_and_tells_none():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 9),
        Transition("Look", nothing, inline=True, inputs=[Arcs.read("rest", "Vat", amount="all"), Arcs.inhibit("full", "Vat", amount=10)]),
    ], record_events=True)
    await NetOperations.fire(net, "Look")
    assert [event.amounts for event in net.drain_events()] == [(), ()]
