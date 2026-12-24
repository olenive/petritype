"""A parameter set works out again, from the same start, the due instant of a timed
transition and of a try that names it (rules/time.md 12, 24), and leaves a firing's deadline
as its first launch gave it (rules/time.md 17): alike by ``NetParams.set``, by the runtime's
``SetParam``, by a control's press and by the wire's ``set_param``. No test waits by time:
the clocks stand still."""

import asyncio
import datetime
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, ControlSpec, Net, NetOperations, Parameter, Place, RunContext, Runner, SetParam,
    Timings, Transition, petri_net,
)
from petritype.core.net_components import NetParams
from tests.test_runner_owner import Harness

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)


def growing(start: datetime.datetime, number: int, pause: float) -> datetime.datetime:
    """A designer's wait: ``pause`` seconds for each try made; one below 0 fails."""
    if pause < 0:
        raise ValueError("no wait below nothing")
    return start + number * pause * SECOND


def declined(x: int) -> None:
    raise ValueError("declined")


WAITS = {"a standard wait": Timings.after(Parameter("pause")), "a designer's wait": Timings.wait_function(growing)}


@petri_net(name="paused-till", controls={"pause": ControlSpec("Charge", "slider", "Pause", lambda value: SetParam("pause", value), {"min": -100, "max": 100})})
def till(wait: str = "a designer's wait") -> Net:
    """``Charge``, declined, waits ``pause`` between its tries and has a deadline ``pause``
    after its launch; ``Bake``, timed, is due ``pause`` after it is enabled."""
    pause: Any = 60.0 if wait == "a designer's wait" else 60 * SECOND
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Dough", int, [1]),
        Transition("Charge", declined, inputs=[Arcs.take("x", "Orders")], inline=True, tries=3,
                   wait_between_tries=WAITS[wait], net_time_deadline=Timings.after(Parameter("limit"))),
        Transition("Bake", lambda x: None, inputs=[Arcs.take("x", "Dough")], inline=True,
                   timing=Timings.after(Parameter("limit"))),
    ], params={"pause": pause, "limit": 600 * SECOND}, clock=Clock.simulated(NINE), exposed=True)


def by_a_command(net: Net, name: str, value: Any) -> None:
    ctx = RunContext(net=net, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(SetParam(name, value))
    assert Runner.drain_inbox(ctx) == 1


BY = pytest.mark.parametrize("sets", [NetParams.set, by_a_command], ids=["a call", "a command"])


@BY
@pytest.mark.parametrize("wait", WAITS)
@pytest.mark.parametrize("seconds", [1, 90])
def test_a_wait_between_tries_is_worked_out_again_from_the_same_start(
    wait: str, seconds: int, sets: Callable[[Net, str, Any], None],
):
    """Set 10 s after the try failed, to a wait that has passed, or a longer one."""
    async def go() -> None:
        net = till(wait)
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.next_try_at == NINE + 60 * SECOND
        NetOperations.advance(net, by=10 * SECOND)
        sets(net, "pause", seconds * SECOND if wait == "a standard wait" else float(seconds))
        assert firing.next_try_at == NINE + seconds * SECOND
        await NetOperations.catch_up(net)
        assert firing.try_number == (2 if seconds == 1 else 1)

    asyncio.run(go())


@BY
def test_a_wait_that_fails_as_it_is_worked_out_again_fails_its_firing_at_the_next_call(
    sets: Callable[[Net, str, Any], None],
):
    async def go() -> None:
        net = till()
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None
        sets(net, "pause", -1.0)
        assert firing.outcome is None, "a setting fails nothing"
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.kind == "net_function"
        assert str(firing.outcome.error.__cause__) == "no wait below nothing"

    asyncio.run(go())


@BY
def test_a_timing_is_worked_out_again_and_a_deadline_is_not(sets: Callable[[Net, str, Any], None]):
    async def go() -> None:
        net = till()
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.deadline_at == NINE + 600 * SECOND
        assert NetOperations.next_due(net) == NINE + 60 * SECOND
        NetOperations.advance(net, by=10 * SECOND)
        sets(net, "limit", 20 * SECOND)
        assert firing.deadline_at == NINE + 600 * SECOND
        assert NetOperations.next_due(net) == NINE + 20 * SECOND, "when Bake is due now"

    asyncio.run(go())


@pytest.mark.asyncio
@pytest.mark.parametrize("method, params", [
    ("set_param", {"param": "pause", "value": 1.0}), ("press", {"control": "pause", "value": 1.0}),
], ids=["set_param", "press"])
async def test_the_wire_works_out_again_the_wait_of_a_firing_between_tries(method: str, params: dict):
    h = Harness(till)
    clock = {"kind": "simulated", "start": "2026-12-12T09:00:00.000Z", "rate": 0}
    assert "result" in (await h.send("load", {"net": "paused-till", "params": {}, "threads": 4, "clock": clock}))[-1]
    await h.send("fire", {"transition": "Charge"})

    async def next_try() -> Optional[str]:
        [state] = await h.send("get_state", {})
        return state["result"]["clock"]["next_due"]

    assert await next_try() == "2026-12-12T09:01:00.000Z"
    assert any("result" in line for line in await h.send(method, params))
    assert await next_try() == "2026-12-12T09:00:01.000Z"
