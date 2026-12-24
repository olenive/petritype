"""A cancel of all a net has under way first fails what is out of time, by its deadline on
the net's clock or by its real-time limit, whether its function runs or it waits between
tries, then cancels the rest (rules/firing.md 23). In a net a firing holds with a token
nothing fails until that firing lets go (rules/nets-inside-nets.md 20): where the cancel
ends the firing and so lets go, what is out of time there fails then, before the rest there
is cancelled; where its abandoned function keeps the token, once that has returned. No test waits by time: clocks stand still, and a function on a thread waits
at a gate."""

import asyncio
import threading
from typing import Any

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, Failed, Firing, ManualTime, Net, NetOperations, PassOn, Place, Timings, Transition,
    TryFailed,
)
from tests.test_a_deadline_told_late_says_who_held_the_net import PASSED, heard
from tests.test_what_is_due_in_a_net_a_firing_holds_waits_for_it_to_let_go import BY_ITS_TOKEN, HOLDS, MINUTE, NINE, Yard

ITS_TRY = "its try had failed: ValueError: declined"
CANCELLED = "CancelledError: the firing was cancelled before it landed"


def ends(firings: list[Firing]) -> list[tuple[str, Any]]:
    """Each firing's transition and how it failed, ``None`` where it landed."""
    return [(each.transition, each.outcome.kind) for each in firings]


class Shop:
    """``Hold``, reserved first, and ``Charge``, whose function waits at ``gate`` unless it
    is ``declined``, when its first try fails at once and it waits two minutes between tries."""

    def __init__(self, declined: bool = False, **charge: Any) -> None:
        self.gate, self.source, self.declined = threading.Event(), ManualTime(NINE), declined
        self.net = NetOperations.build([
            Place("Boards", int, [1]), Place("Orders", int, [7]),
            Transition("Hold", lambda x: None, inputs=[Arcs.take("x", "Boards")], waits_for_launch=True, inline=True),
            Transition("Charge", self.charge, inputs=[Arcs.take("x", "Orders")], tries=2, inline=declined,
                       wait_between_tries=Timings.after(2 * MINUTE), **charge),
        ], clock=Clock.simulated(NINE, source=self.source), record_events=True)

    def charge(self, x: int) -> None:
        if self.declined:
            raise ValueError("declined")
        assert self.gate.wait(5), "the test never opened the gate"

    async def cancelled_after(self, minutes: float) -> list[tuple[str, Any]]:
        """``Hold`` reserved and ``Charge`` launched; ``minutes`` on, by the net's clock and in
        real time, what the cancel hands back."""
        try:
            for name in ("Hold", "Charge"):
                assert await NetOperations.fire(self.net, name) is not None
            NetOperations.advance(self.net, by=minutes * MINUTE)
            self.source.move_on(minutes * MINUTE)
            return ends(await NetOperations.cancel_in_flight(self.net))
        finally:
            self.gate.set()

    def told(self) -> list[tuple[str, str]]:
        """What was told of the end of ``Charge`` and of its tries."""
        return [(event.kind, event.error) for event in self.net.drain_events()
                if isinstance(event, (Failed, TryFailed)) and event.transition == "Charge"]


@pytest.mark.parametrize("declined", [False, True], ids=["in flight", "between tries"])
def test_a_firing_past_its_deadline_fails_by_it_and_comes_first(declined: bool):
    shop = Shop(declined, net_time_deadline=Timings.after(MINUTE))
    assert asyncio.run(shop.cancelled_after(1)) == [("Charge", "deadline_passed"), ("Hold", "cancelled")]
    told = shop.told()
    assert told[-1][0] == "deadline_passed" and told[-1][1].startswith("DeadlinePassedError: firing 2 of transition 'Charge'")
    assert told[-1][1].endswith(f"; {ITS_TRY}") == declined
    assert shop.net.place("Orders").tokens == [7]


@pytest.mark.parametrize("declined", [False, True], ids=["in flight", "between tries"])
def test_a_firing_before_its_deadline_is_cancelled(declined: bool):
    shop = Shop(declined, net_time_deadline=Timings.after(MINUTE))
    assert asyncio.run(shop.cancelled_after(0.5)) == [("Hold", "cancelled"), ("Charge", "cancelled")]
    assert shop.told()[-1] == ("cancelled", f"{CANCELLED}; {ITS_TRY}" if declined else CANCELLED)


def test_a_failure_by_a_deadline_the_cancel_found_switches_its_transition_off():
    shop = Shop(True, net_time_deadline=Timings.after(MINUTE), switched_off_when_failed=True)
    asyncio.run(shop.cancelled_after(1))
    assert "Charge" in shop.net.switched_off


def test_a_try_past_its_real_time_limit_fails_and_its_firing_is_cancelled_between_tries():
    """The limit fails the try alone, another following (rules/firing.md 25); between tries
    no real-time limit runs, so the firing is then cancelled, the try told after."""
    shop = Shop(real_time_limit=60)
    assert asyncio.run(shop.cancelled_after(1)) == [("Hold", "cancelled"), ("Charge", "cancelled")]
    first, last = shop.told()
    assert first[0] == "timed_out"
    assert last == ("cancelled", f"{CANCELLED}; its try had failed: {first[1]}")


def test_a_last_try_past_its_real_time_limit_fails_by_it_and_comes_first():
    shop = Shop(real_time_limit=60)
    shop.net = NetOperations.build([
        Place("Boards", int, [1]), Place("Orders", int, [7]), shop.net.transition_named("Hold"),
        Transition("Charge", shop.charge, inputs=[Arcs.take("x", "Orders")], real_time_limit=60),
    ], clock=Clock.simulated(NINE, source=shop.source), record_events=True)
    assert asyncio.run(shop.cancelled_after(1)) == [("Charge", "timed_out"), ("Hold", "cancelled")]


async def cancelled(yard: Yard, how: str) -> tuple[list[tuple[str, Any]], list[str]]:
    """``Charge``, in the till, between tries past its deadline as ``Move`` holds the till;
    then the cancel of the net around. What it handed back, and the end of ``Charge`` told."""
    told = heard(yard.net)
    await yard.held(how)
    return ends(await NetOperations.cancel_in_flight(yard.net)), [event.error for event in told]


@pytest.mark.parametrize("holds", HOLDS)
def test_a_firing_past_its_deadline_fails_by_it_once_the_cancel_ended_what_held_its_net(holds: str):
    """``Move`` is reserved. Held by its token, the till is let go as ``Move`` is cancelled,
    and ``Charge`` fails late then; held at its port, it fails before anything is cancelled."""
    yard = Yard(holds, "a deadline")
    handed, told = asyncio.run(cancelled(yard, "reserved"))
    held = holds in BY_ITS_TOKEN
    by_deadline, by_cancel = ("Charge", "deadline_passed"), ("Move", "cancelled")
    assert handed == ([by_cancel, by_deadline] if held else [by_deadline, by_cancel])
    late = f"; it failed late, since firing 1 of transition 'Move' of net '#{yard.net.net_id}' held its net"
    assert told == [f"DeadlinePassedError: {PASSED}{late if held else ''}; {ITS_TRY}"]
    assert yard.till.place("Orders").tokens == [7]


@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_a_firing_past_its_deadline_fails_by_it_as_what_held_its_net_lands_in_the_cancel(holds: str):
    async def go() -> None:
        yard = Yard(holds, "a deadline")
        told = heard(yard.net)
        await yard.held("in flight")
        yard.gate.set()
        await NetOperations.until_returned(yard.net)
        handed = ends(await NetOperations.cancel_in_flight(yard.net))
        assert handed == [("Move", None), ("Charge", "deadline_passed")]
        assert [event.kind for event in told] == ["deadline_passed"]

    asyncio.run(go())


@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_a_firing_past_its_deadline_fails_by_it_once_the_abandoned_function_that_kept_its_net_has_returned(holds: str):
    """``Move``'s function runs on as the cancel abandons it, and keeps the till: nothing
    fails there yet. ``Charge`` had failed before the cancel asked, which neither asks its
    cancel nor hands it back."""
    async def go() -> None:
        yard = Yard(holds, "a deadline")
        try:
            handed, told = await cancelled(yard, "in flight")
            [record] = AbandonedFunctions.of(yard.net)
            assert handed == [("Move", "cancelled")] and told == []
        finally:
            yard.gate.set()
        told = heard(yard.net)
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(yard.net)
        assert [event.error for event in told] == [
            f"DeadlinePassedError: {PASSED}; it failed late, since the function of firing 1 of transition 'Move' of net "
            f"'#{yard.net.net_id}', abandoned when its firing was cancelled, held its net; {ITS_TRY}",
        ]

    asyncio.run(go())


def test_what_fails_in_a_net_let_go_of_by_what_the_cancel_landed_comes_before_what_it_cancels():
    """``Move`` took the token that carries the till and has returned: the cancel lands it,
    looks into the till where it now stands, and fails ``Charge`` there by its deadline, all
    before it cancels ``Hold``, reserved first."""
    async def go() -> None:
        def move(till: Net, go: int) -> PassOn:
            assert gate.wait(5), "the test never opened the gate"
            return PassOn(till)

        gate = threading.Event()
        till = NetOperations.build([
            Place("Orders", int, [7]),
            Transition("Charge", Shop(True).charge, inputs=[Arcs.take("x", "Orders")], tries=2, inline=True,
                       wait_between_tries=Timings.after(2 * MINUTE), net_time_deadline=Timings.after(MINUTE)),
        ])
        net = NetOperations.build([
            Place("Boards", int, [1]), Place("Bay", Net, [till], nested=True), Place("Moved", Net, nested=True),
            Place("Go", int, [1]),
            Transition("Hold", lambda x: None, inputs=[Arcs.take("x", "Boards")], waits_for_launch=True, inline=True),
            Transition("Move", move, inputs=[Arcs.take("till", "Bay"), Arcs.take("go", "Go")],
                       outputs=[Arcs.output("moved", "Moved", passes_on="till")]),
        ], clock=Clock.simulated(NINE))
        await NetOperations.fire(net, "Hold")
        await NetOperations.fire(till, "Charge")
        move = await NetOperations.fire(net, "Move")
        assert move is not None
        NetOperations.advance(net)
        gate.set()
        await NetOperations.until_returned(net)
        assert ends(await NetOperations.cancel_in_flight(net)) == [
            ("Move", None), ("Charge", "deadline_passed"), ("Hold", "cancelled"),
        ]

    asyncio.run(go())


def test_what_a_cancel_landed_and_failed_in_one_net_comes_in_the_order_launched():
    """``Charge``, launched first, passes its deadline between tries; ``Paint`` has returned."""
    async def go() -> None:
        gate = threading.Event()
        net = NetOperations.build([
            Place("Orders", int, [7]), Place("Pots", int, [1]),
            Transition("Charge", Shop(True).charge, inputs=[Arcs.take("x", "Orders")], tries=2, inline=True,
                       wait_between_tries=Timings.after(2 * MINUTE), net_time_deadline=Timings.after(MINUTE)),
            Transition("Paint", lambda x: gate.wait(5) and None, inputs=[Arcs.take("x", "Pots")]),
        ], clock=Clock.simulated(NINE))
        await NetOperations.fire(net, "Charge")
        await NetOperations.fire(net, "Paint")
        NetOperations.advance(net, by=MINUTE)
        gate.set()
        await NetOperations.until_returned(net)
        assert ends(await NetOperations.cancel_in_flight(net)) == [("Charge", "deadline_passed"), ("Paint", None)]

    asyncio.run(go())
