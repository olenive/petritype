"""A fire, a step and a launch first land in every net of their tree, as a run's round does,
and may give another call its turn as they stop an async function out of time there. Where
a firing launched in that turn holds their net, with its token or at one of its ports, they
are refused, as where one held it before, and nothing launches there
(rules/nets-inside-nets.md 5, 20). What landed first stands. No test waits by time: the clocks read a source moved by hand."""

import asyncio
from typing import Any, Awaitable, Callable

import pytest

from petritype import (
    ExecutionMode, HeldByFiringError, Net, NetOperations, RunContext, Runner, SubnetHeldError,
)
from petritype.core.net_components import EncapsulatedNets
from tests.test_a_cancel_ends_what_was_under_way_when_it_asked import fired, how, in_a_turn_of
from tests.test_a_cancel_looks_again_whether_its_net_is_held_once_it_has_landed import HOLDS, Yard

CALLS: dict[str, Callable[[Net], Awaitable[Any]]] = {
    "a fire by name": lambda net: NetOperations.fire(net, "Pour Bay"),
    "a fire": NetOperations.fire,
    "a step": NetOperations.step,
    "a launch": lambda net: NetOperations.launch(net, "Hold Bay"),
    "a sequential run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.SEQUENTIAL)),
    "a concurrent run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)),
}


@pytest.mark.parametrize("reserved", [True, False], ids=["reserved", "in flight"])
@pytest.mark.parametrize("holds", HOLDS)
@pytest.mark.parametrize("call", CALLS)
def test_a_call_that_would_launch_in_a_net_held_as_it_landed_around_it_is_refused(
    call: str, holds: str, reserved: bool, monkeypatch: pytest.MonkeyPatch,
):
    async def go() -> None:
        yard, late = Yard(holds, reserved), []
        hold, park = await yard.begun()

        async def meanwhile() -> None:
            late.append(await fired(yard.net, "Move"))

        given = in_a_turn_of(monkeypatch, "landing", yard.yard, meanwhile)
        try:
            with pytest.raises(SubnetHeldError if holds == "holds its port" else HeldByFiringError):
                await asyncio.wait_for(CALLS[call](yard.bay), 5)  # a run that went on would wait for ``Park``
            assert given and how(park) == "timed_out", "what was out of time has failed"
            assert list(yard.bay._live.values()) == [hold._flight] and hold.reserved, "nothing launched"
            assert late[0].outcome is None
        finally:
            yard.gate.set()
        await NetOperations.cancel_in_flight(yard.net)

    asyncio.run(go())


@pytest.mark.parametrize("call", CALLS)
def test_a_call_goes_on_where_no_firing_holds_its_net_after_such_a_turn(call: str, monkeypatch: pytest.MonkeyPatch):
    """The program fires ``Pour`` of ``Yard`` in the turn."""
    async def go() -> None:
        yard = Yard(HOLDS[0], True)
        hold, _park = await yard.begun()
        for name in ("Park Bay", "Pour Bay") if "run" in call else ():
            NetOperations.switch_off(yard.bay, name)  # their functions never return

        async def meanwhile() -> None:
            await fired(yard.yard, "Pour Yard")

        given = in_a_turn_of(monkeypatch, "landing", yard.yard, meanwhile)
        await CALLS[call](yard.bay)
        assert given
        launched = [flight for flight in yard.bay._live.values() if not flight.reserved]
        assert "run" in call or launched or hold.ended
        await NetOperations.cancel_in_flight(yard.net)

    asyncio.run(go())


@pytest.mark.parametrize("call", ["a fire by name", "a step", "a launch"])
def test_a_call_whose_landing_gave_no_turn_looks_no_more(call: str, monkeypatch: pytest.MonkeyPatch):
    """It looks once, before it lands, however many firings the nets around have."""
    async def go() -> None:
        yard = Yard(HOLDS[0], True)
        await fired(yard.bay, "Hold Bay")
        looked: list[str] = []
        ensure = EncapsulatedNets.ensure_not_driven

        def ensuring(net: Net, act: str, **more: Any) -> None:
            looked.append(act)
            ensure(net, act, **more)

        monkeypatch.setattr(EncapsulatedNets, "ensure_not_driven", staticmethod(ensuring))
        await CALLS[call](yard.bay)
        assert len(looked) == 1
        await NetOperations.cancel_in_flight(yard.net)

    asyncio.run(go())
