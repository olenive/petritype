"""A firing between tries whose deadline passed while another firing, or its abandoned
function, held its net with a token fails once the net is let go
(rules/nets-inside-nets.md 20). Its error and its ``failed`` line say when the deadline
passed and that it failed late, since that firing held its net, the last to let go where
several did. One nothing held says nothing of it. No test sleeps: clocks stand still, and
a function on a thread waits at a gate."""

import asyncio
import datetime
from typing import Any

import pytest

from petritype import AbandonedFunctions, Failed, Nested, Net, NetOperations, petri_net
from petritype.core.net_components import DeadlinePassedError
from tests.test_the_wire_tells_the_clock import STILL, at, loaded
from tests.test_what_is_due_in_a_net_a_firing_holds_waits_for_it_to_let_go import BY_ITS_TOKEN, HOW, Yard
from tests.test_what_waits_in_a_held_net_is_named_with_the_firing_that_holds_it import yard_beside

PASSED = (
    "firing 1 of transition 'Charge' had not landed by its net-time deadline, 2026-12-12T09:01:00.000Z: it was between "
    "tries, and its next try never runs"
)


def heard(net: Net) -> list[Failed]:
    """Each ``Failed`` of ``Charge`` told from now on to an observer of ``net``."""
    told: list[Failed] = []

    def observer(event: Any, _path: Any, _net: Net) -> None:
        inner = event.event if isinstance(event, Nested) else event
        if isinstance(inner, Failed) and inner.transition == "Charge":
            told.append(inner)

    NetOperations.observe(net, observer)
    return told


async def ends_with(yard: Yard, firing: Any, told: list[Failed], words: str) -> None:
    """``firing`` has failed at the next call that lands, its error and event in ``words``."""
    await NetOperations.catch_up(yard.net)
    error = firing.outcome.error.__cause__
    assert isinstance(error, DeadlinePassedError) and str(error) == words
    assert error.deadline_at == datetime.datetime(2026, 12, 12, 9, 1, tzinfo=datetime.timezone.utc)
    assert [event.error for event in told] == [f"DeadlinePassedError: {words}; its try had failed: ValueError: declined"]


@HOW
@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_a_deadline_told_late_names_the_firing_that_held_the_net(holds: str, how: str):
    async def go() -> None:
        yard = Yard(holds, "a deadline")
        told = heard(yard.net)
        try:
            firing = await yard.held(how)
        finally:
            yard.gate.set()
        await yard.let_go(how)
        await ends_with(
            yard, firing, told,
            f"{PASSED}; it failed late, since firing 1 of transition 'Move' of net '#{yard.net.net_id}' held its net",
        )

    asyncio.run(go())


@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_a_deadline_told_late_names_the_abandoned_function_that_held_the_net(holds: str):
    """The deadline passes once ``Move``'s firing has run out of time, its function
    keeping the token."""
    async def go() -> None:
        yard = Yard(holds, "a deadline", real_time_limit=1)
        told = heard(yard.net)
        try:
            firing = await yard.held("in flight", advanced=False)
            yard.source.move_on(datetime.timedelta(seconds=1))
            await NetOperations.catch_up(yard.net)
            [record] = AbandonedFunctions.of(yard.net)
            NetOperations.advance(yard.net)
        finally:
            yard.gate.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await ends_with(
            yard, firing, told,
            f"{PASSED}; it failed late, since the function of firing 1 of transition 'Move' of net "
            f"'#{yard.net.net_id}', abandoned when its firing ran out of time, held its net",
        )

    asyncio.run(go())


@pytest.mark.parametrize("holds", ["takes its token", "holds its port"])
def test_a_deadline_that_nothing_held_up_names_no_firing(holds: str):
    """The firing let the net go before the deadline passed, or holds it at a port, where
    a deadline fails its firing at the next call."""
    async def go() -> None:
        yard = Yard(holds, "a deadline")
        told = heard(yard.net)
        firing = await yard.held("reserved", advanced=False)
        if holds != "holds its port":
            await yard.let_go("reserved")
        NetOperations.advance(yard.net)
        await ends_with(yard, firing, told, PASSED)

    asyncio.run(go())


def test_of_two_firings_that_held_the_net_the_last_to_let_it_go_is_named():
    async def go() -> None:
        net, inner = yard_beside(what="a deadline", looks=2)
        firing = await NetOperations.fire(inner, "Charge")
        for _each in range(2):
            await NetOperations.fire(net, "Look")
        NetOperations.advance(net)
        for number in (2, 1):
            await NetOperations.cancel(net, firing=number)
        await NetOperations.catch_up(net)
        assert str(firing.outcome.error.__cause__) == (
            f"{PASSED}; it failed late, since firing 1 of transition 'Look' of net '#{net.net_id}' held its net"
        )

    asyncio.run(go())


@pytest.mark.asyncio
async def test_the_wire_names_the_net_of_the_firing_as_a_request_addresses_it():
    inners: list[Net] = []

    @petri_net(name="yard")
    def yard() -> Net:
        net, inner = yard_beside(what="a deadline")
        inners.append(inner)
        return net

    h = await loaded(yard, clock=STILL, net="yard")
    await NetOperations.fire(inners[-1], "Charge")
    await h.send("fire", {"transition": "Look"})
    await h.send("advance", {})
    await h.send("cancel", {"transition": "Look"})
    lines = await h.send("fire", {})
    [failed] = [
        line["params"]["event"]["params"] for line in lines
        if line.get("method") == "nested" and line["params"]["event"]["method"] == "failed"
    ]
    assert failed["error"] == (
        f"DeadlinePassedError: firing 1 of transition 'Charge' had not landed by its net-time deadline, {at(60)}: it was "
        f"between tries, and its next try never runs; it failed late, since firing 1 of transition 'Look' of net 'yard' "
        f"held its net; its try had failed: ValueError: declined"
    )
