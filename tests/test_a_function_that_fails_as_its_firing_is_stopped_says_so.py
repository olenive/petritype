"""A function that fails as the library ends its firing for time or cancels it, before
anything is abandoned, says so: the firing is told by the limit or the cancel, first in
time, as before, and its function's own failure goes on after it, ``"<the limit or the
cancel>; then its transition function failed: <its error>"``, or its placement
function failed. So for an async function the library stops, which raises something
other than its cancellation as it stops, also logged at warning level with its
traceback, as an abandoned function's late error is; and for a function on a thread that
raises after a call has found its firing out of time, or has set out to cancel it, and
before the call abandons it, which is then not abandoned, so no ``FunctionReturned``
could tell its error.

Each function is gated on events: an async one waits until the library stops it, and
one on a thread is let go between the call's look and its abandonment."""

import asyncio
import datetime
import logging
import threading
from typing import Optional

import pytest

from petritype import (
    Arcs, Clock, Failed, FunctionReturned, ManualTime, Net, NetOperations, Place, Placement, Transition,
)
from petritype.core.firings import Flights
from petritype.core.net_components import AbandonedFunctions

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
LIMIT = 0.03
PAST_THE_LIMIT = datetime.timedelta(seconds=1)
LOGGERS = ("petritype.core.firings", "petritype.core.net_components")


class Cracked(Exception):
    """A pot that breaks as its firing is stopped."""


class Kiln:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack. ``Dry``'s function says it has
    begun, then, as a task, waits until the library stops it and ends as ``ends`` says:
    ``"raises"``; ``"places"``, returning to a placement function that raises;
    ``"stops"``, letting the stop go on out of it; or ``"returns"``. On a thread it
    waits for ``open`` and raises. Real time is ``source``, moved by hand."""

    def __init__(self, ends: str, run_async: bool = True) -> None:
        self.ends = ends
        self.entered = threading.Event()
        self.open = threading.Event()
        self.threads: list[threading.Thread] = []
        self.source = ManualTime(NINE)
        self.net: Net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition(
                "Dry", self.dry_async if run_async else self.dry,
                placement_function=self.place if ends == "places" else None,
                inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")], real_time_limit=LIMIT,
            ),
        ], record_events=True, exposed=True, clock=Clock.real(self.source))

    def dry(self, pot: str) -> str:
        self.threads.append(threading.current_thread())
        self.entered.set()
        assert self.open.wait(5), "the test never opened the kiln"
        raise Cracked(f"{pot} cracked as it cooled")

    async def dry_async(self, pot: str) -> str:
        self.entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if self.ends == "stops":
                raise
            if self.ends == "raises":
                raise Cracked(f"{pot} cracked as it was stopped") from None
        return pot

    @staticmethod
    def place(pot: str) -> Placement:
        raise Cracked(f"no room on the shelf for {pot}")

    async def stopped(self, how: str) -> Failed:
        """Fire ``Dry`` and, once its function has begun, end its firing as ``how``
        says, out of time or cancelled; its ``Failed``, with nothing abandoned."""
        firing = await NetOperations.fire(self.net, "Dry")
        assert firing is not None
        assert await asyncio.to_thread(self.entered.wait, 5), "the function never began"
        if how == "timed_out":
            self.source.move_on(PAST_THE_LIMIT)
            await NetOperations.wait(self.net, [firing])
        else:
            await NetOperations.cancel_in_flight(self.net)
        assert firing.outcome is not None and firing.outcome.kind == how
        assert firing.outcome.error is not None and firing.outcome.error.__cause__ is not None
        await NetOperations.catch_up(self.net)
        told = self.net.drain_events()
        [failed] = [event for event in told if isinstance(event, Failed)]
        assert not failed.abandoned and AbandonedFunctions.of(self.net) == (), "nothing runs on"
        assert not any(isinstance(event, FunctionReturned) for event in told)
        assert failed.error.startswith(words(firing.outcome.error.__cause__)), "the limit or the cancel first"
        assert self.net.place("Rack").tokens == ["Teapot"] and self.net.place("Shelf").tokens == []
        return failed


def words(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name in LOGGERS and record.levelno >= logging.WARNING]


@pytest.mark.parametrize("how, why", [("timed_out", "it ran out of time"), ("cancelled", "it was cancelled")])
@pytest.mark.parametrize("ends, then", [
    ("raises", "its transition function failed: Cracked: Teapot cracked as it was stopped"),
    ("places", "its placement function failed: Cracked: no room on the shelf for Teapot"),
], ids=["raises", "places"])
def test_an_async_function_that_raises_as_it_is_stopped_is_told_after_the_stop(
    caplog: pytest.LogCaptureFixture, how: str, why: str, ends: str, then: str,
):
    kiln = Kiln(ends)

    async def go() -> None:
        failed = await kiln.stopped(how)
        assert failed.kind == how, "the kind told as before"
        assert failed.error.endswith(f"; then {then}")
        [logged] = warnings_of(caplog)
        error = then.split(": ", 1)[1]
        assert logged.getMessage() == (
            f"the function of firing 1 of transition 'Dry' of net '#{kiln.net.net_id}', stopped as {why}, raised as "
            f"it stopped, and nothing it did lands: {error}"
        )
        assert logged.exc_info is not None and isinstance(logged.exc_info[1], Cracked), "with its traceback"

    with caplog.at_level(logging.WARNING):
        asyncio.run(go())


@pytest.mark.parametrize("how", ["timed_out", "cancelled"])
@pytest.mark.parametrize("ends", ["stops", "returns"])
def test_an_async_function_the_stop_ends_without_an_error_is_told_by_the_stop_alone(
    caplog: pytest.LogCaptureFixture, how: str, ends: str,
):
    kiln = Kiln(ends)

    async def go() -> Optional[Failed]:
        return await kiln.stopped(how)

    with caplog.at_level(logging.WARNING):
        failed = asyncio.run(go())
    assert failed is not None and "; then " not in failed.error
    assert warnings_of(caplog) == []


def test_a_function_on_a_thread_that_raises_before_it_could_be_abandoned_is_told_after_the_limit(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
):
    """The call has looked and found the firing out of time with its function still
    running; the function raises and ends before the call abandons it. It is not
    abandoned, and its error is told after the limit, not lost."""
    kiln = Kiln("raises", run_async=False)
    timed_out = NetOperations._timed_out

    def between_the_look_and_the_abandonment(transition, firing_ids, net, cancelled=False):
        kiln.open.set()
        [thread] = kiln.threads
        thread.join(5)
        assert not thread.is_alive(), "the function ended"
        return timed_out(transition, firing_ids, net, cancelled)

    monkeypatch.setattr(NetOperations, "_timed_out", staticmethod(between_the_look_and_the_abandonment))

    async def go() -> Failed:
        return await kiln.stopped("timed_out")

    with caplog.at_level(logging.WARNING):
        failed = asyncio.run(go())
    assert failed.kind == "timed_out"
    assert failed.error.endswith("; then its transition function failed: Cracked: Teapot cracked as it cooled")
    assert "ran past its real_time_limit of 0.03 s" in failed.error.split("; then ")[0]
    assert warnings_of(caplog) == [], "told on its firing's failure, as a failure in time is"


def test_a_function_on_a_thread_that_raises_as_its_cancel_is_made_is_told_after_the_cancel(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
):
    """A cancel of what is in flight has landed what had returned; the function raises
    and ends before the cancel reaches its firing, which is cancelled whatever it came
    to, as before, its error told after the cancel."""
    kiln = Kiln("raises", run_async=False)
    cancel = Flights.cancel

    async def after_what_had_returned_landed(flights):
        kiln.open.set()
        [thread] = kiln.threads
        thread.join(5)
        assert not thread.is_alive(), "the function ended"
        return await cancel(flights)

    monkeypatch.setattr(Flights, "cancel", staticmethod(after_what_had_returned_landed))

    async def go() -> Failed:
        return await kiln.stopped("cancelled")

    with caplog.at_level(logging.WARNING):
        failed = asyncio.run(go())
    assert failed.error == (
        "CancelledError: the firing was cancelled before it landed; then its transition function failed: Cracked: "
        "Teapot cracked as it cooled"
    )
    assert warnings_of(caplog) == []
