"""What a firing moves at quantitative places is told on its own events, ``Reserved``, ``Launched``,
``Landed`` and ``Failed``: each amount with the level of its place as that event left it."""

from typing import Any

import pytest

from petritype import (
    Arcs, Failed, Landed, Launched, Level, NetOperations, Place, QuantitativePlace, Reserved, Transition,
)
from petritype.core.events import FiringAmount

pytestmark = pytest.mark.asyncio


def pouring(function: Any = lambda: None, **declared: Any):
    return NetOperations.build([
        QuantitativePlace("Vat", "whole", 7), QuantitativePlace("Tank", "whole", 1, capacity=9),
        Transition("Pour", function, inline=True, **declared,
                   inputs=[Arcs.take("syrup", "Vat", amount=2)],
                   outputs=[Arcs.output("mix", "Tank", amount=5), Arcs.output("back", "Vat", amount=1)]),
    ], record_events=True)


def amounts(vat: Level, tank: Level) -> tuple[FiringAmount, ...]:
    return (
        FiringAmount("syrup", "Vat", "take", 2, vat), FiringAmount("mix", "Tank", "put", 5, tank),
        FiringAmount("back", "Vat", "put", 1, vat),
    )


UNDER_WAY = amounts(Level(amount=5, out=2), Level(amount=1, coming=5, capacity=9))


async def test_a_launch_and_a_landing_tell_each_amount_with_the_level_they_leave():
    net = pouring()
    await NetOperations.fire(net, "Pour")
    launched, landed = net.drain_events()
    assert isinstance(launched, Launched) and launched.tokens == () and launched.amounts == UNDER_WAY
    assert isinstance(landed, Landed) and landed.produced == ()
    assert landed.amounts == amounts(Level(amount=6), Level(amount=6, capacity=9))


async def test_a_reservation_tells_them_and_its_launch_does_not_again():
    net = pouring(waits_for_launch=True)
    await NetOperations.fire(net, "Pour")
    await NetOperations.launch(net, "Pour")
    reserved, launched, landed = net.drain_events()
    assert isinstance(reserved, Reserved) and reserved.amounts == UNDER_WAY
    assert launched.amounts == () and launched.tokens is None and len(landed.amounts) == 3


@pytest.mark.parametrize("cancelled", [True, False])
async def test_a_failure_tells_them_back(cancelled):
    def fails() -> None:
        raise RuntimeError("the pump is blocked")

    net = pouring(fails, waits_for_launch=cancelled)
    await NetOperations.fire(net, "Pour")
    if cancelled:
        await NetOperations.cancel(net, "Pour")
    _first, failed = net.drain_events()
    assert isinstance(failed, Failed) and failed.put_back == ()
    assert failed.amounts == amounts(Level(amount=7), Level(amount=1, capacity=9))


async def test_a_firing_of_tokens_alone_tells_none():
    net = NetOperations.build([
        Place("In", int, [1]), Transition("Drop", lambda token: None, inline=True, inputs=[Arcs.take("token", "In")]),
    ], record_events=True)
    await NetOperations.fire(net, "Drop")
    assert [event.amounts for event in net.drain_events()] == [(), ()]
