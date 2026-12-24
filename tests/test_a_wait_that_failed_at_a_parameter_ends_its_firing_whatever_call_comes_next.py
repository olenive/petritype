"""A wait between tries that fails as a parameter changes fails its firing with its error
at the next call that lands (rules/time.md 23), a cancel among them, which had not been
asked when it failed (rules/firing.md 23), its transition switched on or off. In a net a
firing holds with a token nothing fails until that lets go (rules/nets-inside-nets.md 20).
The protocol runner makes that call itself, at once, on a clock that moves, as for a try
that is due (PROTOCOL.md §6.3). No test waits by time: the clocks stand still or read a
source moved by hand."""

import asyncio
import datetime
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, Failed, Fire, ManualTime, Net, NetOperations, NotReservedError, Place, RunContext, Runner, Timings, Transition,
    TryLaunched, petri_net,
)
from petritype.core.net_components import NetParams
from tests.firing_helpers import as_the_program
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING
from tests.test_runner_owner import Harness, methods

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
FAILED = "ValueError: no wait below nothing"
SWITCHED = pytest.mark.parametrize("on", [True, False], ids=["switched on", "switched off"])


def declined(x: int) -> None:
    raise ValueError("declined")


def pausing(start: datetime.datetime, _number: int, pause: float) -> datetime.datetime:
    if pause < 0:
        raise ValueError("no wait below nothing")
    return start + pause * SECOND


def till(name: str = "Charge", **charge: Any) -> Net:
    """``Hold``, to reserve; and the transition ``name``, declined, which waits ``pause``
    seconds between its tries, below 0 a failure."""
    return NetOperations.build([
        Place("Boards", int, [1]), Place("Orders", int, [7]),
        Transition("Hold", lambda x: None, inputs=[Arcs.take("x", "Boards")], waits_for_launch=True, inline=True),
        Transition(name, declined, inputs=[Arcs.take("x", "Orders")], inline=True, tries=3,
                   wait_between_tries=Timings.wait_function(pausing), **charge),
    ], params={"pause": 60.0}, clock=Clock.simulated(NINE), record_events=True, exposed=True)


async def wait_failed(net: Net, on: bool = True, name: str = "Charge") -> Any:
    """``name``, between tries, its wait failed as ``pause`` was set, nothing called since."""
    firing = await NetOperations.fire(net, name)
    assert firing is not None and firing.between_tries
    if not on:
        NetOperations.switch_off(net, name)
    NetParams.set(net, "pause", -1.0)
    assert firing.outcome is None, "a setting fails nothing"
    return firing


def ends(firings: list[Any]) -> list[tuple[str, Any]]:
    return [(each.transition, each.outcome.kind) for each in firings]


@SWITCHED
def test_a_cancel_of_all_under_way_fails_it_by_the_wait_first(on: bool):
    """``Hold`` was reserved first, and comes after it: it is cancelled."""
    async def go() -> None:
        net = till()
        await NetOperations.fire(net, "Hold")
        await wait_failed(net, on)
        net.drain_events()
        assert ends(await NetOperations.cancel_in_flight(net)) == [("Charge", "net_function"), ("Hold", "cancelled")]
        first, _hold = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (first.transition, first.kind, first.error) == ("Charge", "net_function", FAILED)

    asyncio.run(go())


@SWITCHED
def test_a_cancel_of_that_firing_fails_it_by_the_wait_and_finds_nothing_to_cancel(on: bool):
    async def go() -> None:
        net = till()
        firing = await wait_failed(net, on)
        with pytest.raises(NotReservedError):
            await NetOperations.cancel(net, firing=firing.id)
        assert firing.outcome.kind == "net_function"

    asyncio.run(go())


@SWITCHED
def test_a_catch_up_fails_it_by_the_wait(on: bool):
    async def go() -> None:
        net = till()
        firing = await wait_failed(net, on)
        assert await NetOperations.catch_up(net) == [firing] and firing.outcome.kind == "net_function"

    asyncio.run(go())


def test_a_wait_set_right_again_before_the_cancel_has_not_failed():
    async def go() -> None:
        net = till()
        await wait_failed(net)
        NetParams.set(net, "pause", 60.0)
        assert ends(await NetOperations.cancel_in_flight(net)) == [("Charge", "cancelled")]

    asyncio.run(go())


def test_a_deadline_passed_too_goes_first():
    async def go() -> None:
        net = till(net_time_deadline=Timings.after(SECOND))
        await NetOperations.fire(net, "Charge")
        NetOperations.advance(net, by=SECOND)
        NetParams.set(net, "pause", -1.0)
        assert ends(await NetOperations.cancel_in_flight(net)) == [("Charge", "deadline_passed")]

    asyncio.run(go())


def test_a_failure_by_the_wait_the_cancel_found_switches_its_transition_off():
    async def go() -> None:
        net = till(switched_off_when_failed=True)
        await wait_failed(net)
        await NetOperations.cancel_in_flight(net)
        assert "Charge" in net.switched_off

    asyncio.run(go())


@pytest.mark.parametrize("call", ["cancel_in_flight", "catch_up"])
def test_in_a_net_a_firing_holds_it_fails_once_that_lets_go(call: str):
    """``Move`` is reserved by a command, which lands nothing, once the wait has failed."""
    async def go() -> None:
        inner = till()
        net = NetOperations.build([
            Place("Bay", Net, [inner], nested=True, stepping="passive"),
            Transition("Move", lambda till: None, inputs=[Arcs.read("till", "Bay")], waits_for_launch=True, inline=True),
        ], clock=Clock.simulated(NINE), exposed=True)
        firing = await wait_failed(inner)
        ctx = RunContext(net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire("Move"))
        assert Runner.drain_inbox(ctx) == 1
        if call == "cancel_in_flight":
            assert ends(await NetOperations.cancel_in_flight(net)) == [("Move", "cancelled"), ("Charge", "net_function")]
            return
        await NetOperations.catch_up(net)
        assert firing.outcome is None
        await NetOperations.cancel(net, "Move")
        await NetOperations.catch_up(net)
        assert firing.outcome.kind == "net_function"

    asyncio.run(go())


@SWITCHED
@pytest.mark.parametrize("fails", ["its wait", "its deadline"])
@pytest.mark.parametrize("lands", [True, False], ids=["whose try lands", "whose last try fails"])
def test_let_go_within_a_call_by_a_firing_whose_try_is_due_it_fails_in_that_call(lands: bool, fails: str, on: bool):
    """``Move`` waits between tries as it holds the net; the catch-up launches its try, and
    then fails ``Charge``, by its wait as by a deadline that passed."""
    async def go() -> None:
        tried: list[int] = []
        source = ManualTime(NINE)

        def move(till: Net) -> None:
            tried.append(1)
            if len(tried) == 1 or not lands:
                raise ValueError("not yet")

        inner = till(**({} if fails == "its wait" else {"net_time_deadline": Timings.after(60 * SECOND)}))
        net = NetOperations.build([
            Place("Bay", Net, [inner], nested=True, stepping="passive"),
            Transition("Move", move, inputs=[Arcs.read("till", "Bay")], inline=True, tries=2, switched_off_when_failed=True,
                       wait_between_tries=Timings.after(60 * SECOND)),
        ], clock=Clock.simulated(NINE, rate=1, source=source), exposed=True)
        charge = await NetOperations.fire(inner, "Charge")
        assert charge is not None
        if not on:
            NetOperations.switch_off(inner, "Charge")
        if fails == "its wait":
            NetParams.set(inner, "pause", -1.0)
        ctx = RunContext(net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire("Move"))
        assert Runner.drain_inbox(ctx) == 1
        await NetOperations.catch_up(net)
        assert len(tried) == 1 and charge.between_tries, "held by Move, between tries"
        source.move_on(60 * SECOND)
        await NetOperations.catch_up(net)
        assert len(tried) == 2 and NetOperations.net_held_by(inner) == ()
        assert charge.outcome is not None
        assert charge.outcome.kind == ("net_function" if fails == "its wait" else "deadline_passed")

    asyncio.run(go())


def test_a_try_whose_wait_the_program_makes_fail_as_the_call_works_does_not_launch():
    """``Charge``'s try, the first due, runs as the call works, and the program sets ``pause``
    then: ``Again``'s try, due too, whose wait has failed by now, launches no more."""
    async def go() -> None:
        tries: list[int] = []

        def charge(x: int) -> None:
            tries.append(x)
            if len(tries) == 1:
                raise ValueError("declined")
            as_the_program(lambda: NetParams.set(net, "pause", -1.0))

        net = NetOperations.build([node for name, function in (("Charge", charge), ("Again", declined)) for node in (
            Place(f"{name} in", int, [1]),
            Transition(name, function, inputs=[Arcs.take("x", f"{name} in")], inline=True, tries=3,
                       wait_between_tries=Timings.wait_function(pausing)),
        )], params={"pause": 60.0}, clock=Clock.simulated(NINE), exposed=True)
        await NetOperations.fire(net, "Charge")
        again = await NetOperations.fire(net, "Again")
        NetOperations.advance(net, by=60 * SECOND)
        tried: list[str] = []
        NetOperations.observe(net, lambda event, _path, _net: tried.append(event.transition)
                              if isinstance(event, TryLaunched) else None)
        await NetOperations.catch_up(net)
        assert tried == ["Charge"] and again.outcome.kind == "net_function"

    asyncio.run(go())


@pytest.mark.asyncio
async def test_the_wire_s_reset_tells_the_failure_by_the_wait():
    @petri_net(name="till")
    def build() -> Net:
        return till()

    h = Harness(build)
    clock = {"kind": "simulated", "start": "2026-12-12T09:00:00.000Z", "rate": 0}
    await h.send("load", {"net": "till", "params": {}, "threads": 4, "clock": clock})
    await h.send("fire", {"transition": "Charge"})
    await h.send("set_param", {"param": "pause", "value": -1.0})
    lines = await h.send("reset")
    assert methods(lines)[0] == "failed"
    assert (lines[0]["params"]["kind"], lines[0]["params"]["error"]) == ("net_function", FAILED)


async def loaded(build_net: Any, clock: dict = MOVING) -> tuple[Harness, Net]:
    @petri_net(name="till")
    def build() -> Net:
        return build_net()

    h = Harness(build, real_time=ManualTime(NINE))
    lines = await h.send("load", {"net": "till", "params": {}, "threads": 4, "clock": clock})
    assert "result" in lines[-1] and h.owner._loaded is not None, lines
    return h, h.owner._loaded.outer.net


async def woken_at_once(h: Harness) -> list[dict]:
    """What the runner tells of its own accord, no request made and no time gone by: a
    wake it has replaced tells nothing."""
    lines: list[dict] = []
    while h.pending and not lines:
        lines = await asyncio.wait_for(h.land(again=False), 5)
    return lines


def close(h: Harness) -> None:
    for launch in h.pending:
        launch.coroutine.close()
    h.pending = []


@pytest.mark.asyncio
@SWITCHED
@pytest.mark.parametrize("running", [False, True], ids=["not running", "running"])
async def test_the_runner_wakes_at_once_for_a_wait_that_failed(running: bool, on: bool):
    """A running net stops on the failure; ``Pour``, async, its own firing, holds its next
    turn, which would land the failure too."""
    async def pour(x: int) -> None:
        await asyncio.Event().wait()

    def build() -> Net:
        return NetOperations.build([
            Place("Cups", int, [1]), Transition("Pour", pour, inputs=[Arcs.take("x", "Cups")]),
            Place("Orders", int, [7]),
            Transition("Charge", declined, inputs=[Arcs.take("x", "Orders")], inline=True, tries=3,
                       wait_between_tries=Timings.wait_function(pausing)),
        ], params={"pause": 60.0}, exposed=True)

    h, _net = await loaded(build)
    await h.send("fire", {"transition": "Charge"}, land=False)
    if running:
        await h.send("start", land=False)
    if not on:
        await h.send("switch_off", {"transition": "Charge"}, land=False)
    lines = await h.send("set_param", {"param": "pause", "value": -1.0}, land=False)
    assert "failed" not in methods(lines), "a setting fails nothing"
    lines = await woken_at_once(h)
    assert [each for each in methods(lines) if each != "enabled"] == [
        "failed", *(["execution_stopped"] if running else []),
    ]
    assert (lines[0]["params"]["kind"], lines[0]["params"]["error"]) == ("net_function", FAILED)
    close(h)


@pytest.mark.asyncio
@SWITCHED
async def test_the_runner_wakes_for_it_once_a_firing_that_holds_its_net_lets_go(on: bool):
    """The program's own calls fail the wait and reserve ``Move``, and a request cancels
    ``Move``; while it holds the net no wake comes for the wait that failed."""
    inners: list[Net] = []

    def build() -> Net:
        inners.append(till())
        return NetOperations.build([
            Place("Bay", Net, [inners[-1]], nested=True, stepping="passive"),
            Transition("Move", lambda till: None, inputs=[Arcs.read("till", "Bay")], waits_for_launch=True, inline=True),
        ], exposed=True)

    h, net = await loaded(build)
    firing = await wait_failed(inners[-1], on)
    ctx = RunContext(net, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(Fire("Move"))
    assert Runner.drain_inbox(ctx) == 1
    await h.send("switch_on", {"transition": "Move"}, land=False)
    assert h.pending == [], "held, it fails at no call"
    await h.send("cancel", {"transition": "Move"}, land=False)
    assert firing.outcome is None
    lines = await woken_at_once(h)
    assert lines[0]["params"]["event"]["method"] == "failed" and firing.outcome.kind == "net_function"
    close(h)


@pytest.mark.asyncio
async def test_on_a_clock_that_stands_still_it_waits_for_the_next_request():
    still = {"kind": "simulated", "start": "2026-12-12T09:00:00.000Z", "rate": 0}
    h, _net = await loaded(till, still)
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.send("switch_off", {"transition": "Charge"}, land=False)
    await h.send("set_param", {"param": "pause", "value": -1.0}, land=False)
    assert h.pending == []
    assert methods(await h.send("cancel", {"firing": 99}, land=False))[0] == "failed"
