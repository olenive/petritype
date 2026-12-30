"""A transition function on a thread ends as a call looks whether its firing is out of
time: the two meet in either order, and what is told depends on that order alone.

One that ended before its limit is in time, whenever a call lands it (``rules/time.md``
17), also where the limit passes while that call looks. One that ended past its limit
fails by it, whichever came first (``rules/firing.md`` 17, 20): where the function had
returned or raised as the call ended the firing, nothing runs on, nothing is abandoned
and its own failure is told after the limit; where it had not, it is abandoned until it
returns, and its own failure is told with that return (19).

Every order is the test's choice: the function waits at a gate, the call's look is held
(``Flights._overdue`` wrapped) until the function has ended, and time is moved by
hand."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, FunctionReturned, FunctionStillRunningError, Landed, ManualTime, NetOperations,
    Place, RunContext, Runner, Timings, Transition, TransitionFailedError,
)
from petritype.core.firings import Flights

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
CRACKED = "Cracked: the pot cracked"
LEAD = {
    "timed_out": "TimedOutError: firing 1 of transition 'Dry' ran out of its real_time_limit of 5 s: ",
    "deadline_passed": "DeadlinePassedError: firing 1 of transition 'Dry' had not landed by its net-time deadline, "
                       "2026-12-24T09:00:05.000Z: ",
}
# What follows the limit where the function had ended by then, by whether it raised.
LATE = {
    False: "it ended late, and its result is refused",
    True: f"it failed late; then its transition function failed: {CRACKED}",
}
CALLS = ["a catch-up", "a wait", "a sequential run", "a concurrent run"]


class Cracked(Exception):
    """A pot that breaks as it dries."""


class Kiln:
    """``Rack -(Dry)-> Shelf``, one pot on the rack. ``Dry``, on a thread, waits at
    ``gate``, then passes the pot on or, ``raises``, raises. It has 5 s, by its real-time
    limit or by its deadline as ``limit`` says. ``ended`` is set once the library has
    what it came to."""

    def __init__(self, limit: str, raises: bool, monkeypatch: pytest.MonkeyPatch) -> None:
        self.raises = raises
        self.begun, self.gate, self.ended = threading.Event(), threading.Event(), threading.Event()
        self.source = ManualTime(NINE)
        limits: dict[str, Any] = {"real_time_limit": 5} if limit == "timed_out" else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * SECOND),
        }
        self.net = NetOperations.build([
            Place("Rack", str, ["pot"]), Place("Shelf", str),
            Transition("Dry", self.dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")],
                       **limits),
        ], clock=Clock.real(self.source), record_events=True)
        self.in_the_look: Optional[Callable[[], None]] = None
        returned, overdue = Flights._returned, Flights._overdue

        def watched(*args: Any, **kwargs: Any) -> None:
            returned(*args, **kwargs)
            self.ended.set()

        def looking(flight: Any) -> Any:
            act, self.in_the_look = self.in_the_look, None
            if act is not None:
                assert flight.done is None, "the call found the function running"
                act()
                assert flight.done is not None, "and it has ended before the call reads the time"
            return overdue(flight)

        monkeypatch.setattr(Flights, "_returned", staticmethod(watched))
        monkeypatch.setattr(Flights, "_overdue", staticmethod(looking))

    def dry(self, pot: str) -> str:
        self.begun.set()
        assert self.gate.wait(5), "the test never opened the gate"
        if self.raises:
            raise Cracked("the pot cracked")
        return pot

    def end(self) -> None:
        """Let the function end, and wait until it has."""
        self.gate.set()
        assert self.ended.wait(5), "the function never ended"

    def end_in_time(self) -> None:
        self.source.move_on(4 * SECOND)
        self.end()
        self.source.move_on(5 * SECOND)

    async def fired(self) -> Any:
        firing = await NetOperations.fire(self.net)
        assert firing is not None
        assert await asyncio.to_thread(self.begun.wait, 5), "the function never began"
        NetOperations.switch_off(self.net, "Dry")  # so that no run fires it again with a pot put back
        return firing

    def told(self) -> list[Any]:
        return [event for event in self.net.drain_events() if isinstance(event, (Landed, Failed, FunctionReturned))]


async def look(kiln: Kiln, firing: Any, call: str) -> None:
    if call == "a catch-up":
        await NetOperations.catch_up(kiln.net)
    elif call == "a wait":
        await NetOperations.wait(kiln.net, [firing])
    else:
        mode = ExecutionMode.SEQUENTIAL if call == "a sequential run" else ExecutionMode.CONCURRENT
        try:
            await Runner.run(RunContext(net=kiln.net, mode=mode))
        except TransitionFailedError:
            pass  # told by the net, which the test reads


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("raises", [False, True], ids=["returns", "raises"])
@pytest.mark.parametrize("limit", LEAD)
def test_a_function_that_ends_in_time_as_a_call_looks_is_in_time(
    limit: str, raises: bool, call: str, monkeypatch: pytest.MonkeyPatch,
):
    """The call finds the function running; it ends at 4 s; the time passes 5 s; the
    call then reads the time. The function returned while that landing went on, so the next
    one lands it (``rules/firing.md`` 2): the next catch-up, or the next look of the wait or
    the run."""
    kiln = Kiln(limit, raises, monkeypatch)

    async def go() -> None:
        firing = await kiln.fired()
        kiln.in_the_look = kiln.end_in_time
        await look(kiln, firing, call)
        if call == "a catch-up":
            assert kiln.told() == [] and not firing.ended, "in time, and left for the next landing"
            await NetOperations.catch_up(kiln.net)

    asyncio.run(go())
    assert kiln.in_the_look is None, "the function ended within the look"
    [told] = kiln.told()
    if raises:
        assert isinstance(told, Failed)
        assert (told.kind, told.error, told.abandoned) == ("transition_function", CRACKED, False)
        assert kiln.net.place("Rack").tokens == ["pot"] and kiln.net.place("Shelf").tokens == []
    else:
        assert isinstance(told, Landed)
        assert kiln.net.place("Rack").tokens == [] and kiln.net.place("Shelf").tokens == ["pot"]


@pytest.mark.parametrize("late", [False, True], ids=["in time", "late"])
@pytest.mark.parametrize("raises", [False, True], ids=["returns", "raises"])
@pytest.mark.parametrize("limit", LEAD)
def test_a_function_that_ends_as_a_run_s_cancel_looks_lands_nothing_and_fails_by_its_limit_only_if_late(
    limit: str, raises: bool, late: bool, monkeypatch: pytest.MonkeyPatch,
):
    """Cancelling a run lands nothing first (``rules/firing.md`` 23): the firing of a
    function that ended in time fails as cancelled, or by the function's own failure,
    which came first; that of one that ended late fails by the limit."""
    kiln = Kiln(limit, raises, monkeypatch)
    waits = asyncio.Event()

    async def forever(*_args: Any, **_kwargs: Any) -> None:
        waits.set()
        await asyncio.Event().wait()  # the run looks no more until it is cancelled

    monkeypatch.setattr(Flights, "until_any_returns_or_starts", staticmethod(forever))

    async def go() -> None:
        await kiln.fired()
        run = asyncio.ensure_future(Runner.run(RunContext(net=kiln.net, mode=ExecutionMode.CONCURRENT)))
        await waits.wait()
        if late:
            kiln.source.move_on(9 * SECOND)
        kiln.in_the_look = kiln.end if late else kiln.end_in_time
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run

    asyncio.run(go())
    assert kiln.in_the_look is None, "the function ended within the look"
    [told] = kiln.told()
    assert isinstance(told, Failed) and not told.abandoned
    if late:
        assert told.kind == limit and told.error == LEAD[limit] + LATE[raises]
    elif raises:
        assert (told.kind, told.error) == ("transition_function", CRACKED)
    else:
        assert told.kind == "cancelled"
    assert kiln.net.place("Rack").tokens == ["pot"] and kiln.net.place("Shelf").tokens == []


@pytest.mark.parametrize("ends", ["before the look", "within the look", "after the look"])
@pytest.mark.parametrize("raises", [False, True], ids=["returns", "raises"])
@pytest.mark.parametrize("limit", LEAD)
def test_a_function_that_ends_late_fails_by_its_limit_and_is_abandoned_only_if_it_had_not_ended(
    limit: str, raises: bool, ends: str, monkeypatch: pytest.MonkeyPatch,
):
    """Whichever comes first, the kind is the limit's, the pot goes back and a failure of
    the function's own is told once, after the limit. ``abandoned`` says whether the
    function still ran as the firing ended."""
    kiln = Kiln(limit, raises, monkeypatch)
    net = kiln.net

    async def go() -> None:
        await kiln.fired()
        kiln.source.move_on(9 * SECOND)
        if ends == "before the look":
            kiln.end()
        elif ends == "within the look":
            kiln.in_the_look = kiln.end
        await NetOperations.catch_up(net)
        if ends == "after the look":
            NetOperations.switch_on(net, "Dry")
            with pytest.raises(FunctionStillRunningError):
                await NetOperations.fire(net, "Dry")
            NetOperations.switch_off(net, "Dry")
            [failed] = kiln.told()
            assert isinstance(failed, Failed) and failed.kind == limit and failed.abandoned
            assert failed.error == LEAD[limit] + (
                "its function, abandoned, has not returned, and no net launches beside it until it returns"
            )
            kiln.end()
            await NetOperations.catch_up(net)  # a call on the net tells the return
            [returned] = kiln.told()
            assert isinstance(returned, FunctionReturned)
            assert returned.error == (CRACKED if raises else None)
        else:
            [failed] = kiln.told()
            assert isinstance(failed, Failed) and failed.kind == limit and not failed.abandoned
            assert failed.error == LEAD[limit] + LATE[raises]
        assert net.place("Rack").tokens == ["pot"] and net.place("Shelf").tokens == []
        NetOperations.switch_on(net, "Dry")
        again = await NetOperations.fire(net, "Dry", wait=True)
        assert again is not None and again.ended, "nothing runs on, and the pot is free"

    asyncio.run(go())
