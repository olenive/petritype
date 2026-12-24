"""The library's own cancel of a firing is told in one sentence wherever it is told:
``"the firing was cancelled before it landed"``, on its ``Failed`` and as the cause of
its outcome's error, for a firing reserved, in flight on a thread or as a task, or
between tries, cancelled by ``cancel``, by ``cancel_in_flight``, by a run that lets go
of it or by an arc that cancels what is reserved. Where the cancel stopped an async
function the sentence goes on to say that nothing runs on. The outcome's cause said
``"the firing was cancelled"``.

Each function is gated on events; time passes only when a source moved by hand is
moved."""

import asyncio
import datetime
import threading

import pytest

from petritype import (
    Arcs, Clock, Failed, Firing, ManualTime, Net, NetOperations, Place, RunContext, Runner, Timings, Transition,
    TransitionFailedError,
)

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
CANCEL = "the firing was cancelled before it landed"
WAYS = [
    "cancel_by_name", "cancel_by_id", "reserved", "on_a_thread", "as_a_task", "between_tries", "run_lets_go",
    "cancels_reserved",
]


class Declined(Exception):
    """A till that declines a sale."""


def kiln(work, **settings) -> Net:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack, ``Dry`` doing ``work``."""
    return NetOperations.build([
        Place("Rack", str, ["Teapot"]), Place("Shelf", str),
        Transition("Dry", work, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")], **settings),
    ], record_events=True, exposed=True, clock=Clock.real(ManualTime(NINE)))


def pot(pot: str) -> str:
    return pot


async def cancelled(way: str) -> tuple[Net, Firing]:
    """A firing of ``Dry`` the library cancels as ``way`` says, and the net it was in;
    a function on a thread it abandoned has returned by then."""
    if way in ("cancel_by_name", "cancel_by_id", "reserved"):
        net = kiln(pot, waits_for_launch=True)
        firing = await NetOperations.fire(net, "Dry")
        assert firing is not None and firing.reserved
        if way == "cancel_by_name":
            assert await NetOperations.cancel(net, "Dry") is firing
        elif way == "cancel_by_id":
            assert await NetOperations.cancel(net, firing=firing.id) is firing
        else:
            assert await NetOperations.cancel_in_flight(net) == [firing]
        return net, firing
    if way == "on_a_thread" or way == "run_lets_go":
        entered, gate = threading.Event(), threading.Event()
        threads: list[threading.Thread] = []

        def dry(pot: str) -> str:
            threads.append(threading.current_thread())
            entered.set()
            assert gate.wait(5), "the test never opened the gate"
            return pot

        net = kiln(dry)
        if way == "on_a_thread":
            firing = await NetOperations.fire(net, "Dry")
            assert firing is not None
            assert await asyncio.to_thread(entered.wait, 5), "its function never began"
            assert await NetOperations.cancel_in_flight(net) == [firing]
        else:
            run = asyncio.ensure_future(Runner.run(RunContext(net=net)))
            assert await asyncio.to_thread(entered.wait, 5), "its function never began"
            handles = [flight.handle for flight in net._live.values()]
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
            [firing] = handles
        gate.set()
        for thread in threads:
            await asyncio.to_thread(thread.join, 5)
        await NetOperations.catch_up(net)  # its abandoned function's return is told
        return net, firing
    if way == "as_a_task":
        began = asyncio.Event()

        async def dry_async(pot: str) -> str:
            began.set()
            await asyncio.Event().wait()
            return pot

        net = kiln(dry_async)
        firing = await NetOperations.fire(net, "Dry")
        assert firing is not None
        await began.wait()
        assert await NetOperations.cancel_in_flight(net) == [firing]
        return net, firing
    if way == "between_tries":
        def declines(pot: str) -> str:
            raise Declined("declined")

        net = kiln(declines, inline=True, tries=2, wait_between_tries=Timings.after(datetime.timedelta(hours=1)))
        firing = await NetOperations.fire(net, "Dry")
        assert firing is not None and firing.between_tries
        assert await NetOperations.cancel_in_flight(net) == [firing]
        return net, firing
    # An arc that cancels what is reserved: ``Eat`` takes the token whose net has ``Dry`` reserved.
    inner = kiln(pot, waits_for_launch=True)
    outer = NetOperations.build([
        Place("Dock", Net, [inner], nested=True, stepping="passive"), Place("Gone", int),
        Transition("Eat", lambda m: 1, inputs=[Arcs.take("m", "Dock", cancels_reserved=True)],
                   outputs=[Arcs.output("n", "Gone")], inline=True),
    ])
    inner_firing = await NetOperations.fire(inner, "Dry")
    assert inner_firing is not None and inner_firing.reserved
    await NetOperations.fire(outer, "Eat")
    return inner, inner_firing


@pytest.mark.parametrize("way", WAYS)
def test_the_librarys_cancel_is_told_in_one_sentence_on_its_failed_and_as_its_cause(way: str):
    """Its ``Failed`` and its outcome's cause say the one sentence; between tries the
    try it last failed follows it on ``Failed``."""
    net, firing = asyncio.run(cancelled(way))
    outcome = firing.outcome
    said = f"{CANCEL}: its async function was stopped, and nothing runs on" if way == "as_a_task" else CANCEL
    assert outcome is not None and outcome.kind == "cancelled" and isinstance(outcome.error, TransitionFailedError)
    cause = outcome.error.__cause__
    assert type(cause) is asyncio.CancelledError and str(cause) == said
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    after = "; its try had failed: Declined: declined" if way == "between_tries" else ""
    assert (failed.kind, failed.error) == ("cancelled", f"CancelledError: {said}{after}")
