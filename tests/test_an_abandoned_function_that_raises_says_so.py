"""A function the engine abandoned that raises once abandoned says so: its
``FunctionReturned`` carries ``error``, worded as a ``Failed`` words an error, a
refusal kept on it as on a ``Failed``, and the library logs the error at warning level
as the function ends, traceback and all, before any call on its net has told it. A
function that returns well once abandoned, one its thread lets go of uncalled, and an
async function that the library's own stop ends carry no error and log nothing.
Nothing else changes: the firing has failed already, nothing the function does lands,
and the net launches again once it has returned.

Each function is gated, so that it ends only once its firing has ended, and its end is
awaited with the library's own wait (``NetOperations.until_returned``)."""

import asyncio
import copy
import datetime
import logging
import threading

import pytest

from petritype import (
    Arcs,
    Clock,
    Failed,
    FunctionReturned,
    ManualTime,
    Net,
    NestedNets,
    NetOperations,
    Place,
    Placement,
    ReadOnlyError,
    Timings,
    Transition,
)
from petritype.core.net_components import AbandonedFunctions, _Refusals
from firing_helpers import HeldStarts

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
LIMIT = 0.03
PAST_THE_LIMIT = datetime.timedelta(seconds=1)
DEADLINE = datetime.timedelta(minutes=5)
LOGGER = "petritype.core.net_components"


class Cracked(Exception):
    """A pot that breaks after its firing has failed."""


class Kiln:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack, ``Dry``'s function gated: it
    says it has begun, waits for ``open``, then ends as ``ends`` says: ``"raises"``,
    ``"returns"``, ``"writes"`` a shard onto the shelf of its own net, or, for
    ``"places"``, returns to a placement function that raises. On a thread unless
    ``run_async``, when it waits as a task until the library stops it, then for
    ``open``, and raises, or, for ``"stops"``, lets the library's stop go on out of it.
    Real time is ``source``, moved by hand."""

    def __init__(self, ends: str, run_async: bool = False, deadline: bool = False) -> None:
        self.ends = ends
        self.entered = threading.Event()
        self.open = threading.Event()
        self.source = ManualTime(NINE)
        function = self.dry_async if run_async else self.dry
        limits: dict = {"real_time_limit": LIMIT} if not deadline else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(DEADLINE),
        }
        self.net: Net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition(
                "Dry", function, placement_function=self.place if ends == "places" else None,
                inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")], **limits,
            ),
        ], record_events=True, exposed=True, clock=(
            Clock.simulated(NINE, rate=1, source=self.source) if deadline else Clock.real(self.source)
        ))

    def dry(self, pot: str) -> str:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the kiln"
        return self.end(pot)

    async def dry_async(self, pot: str) -> str:
        self.entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            assert await asyncio.to_thread(self.open.wait, 5), "the test never opened the kiln"
            if self.ends == "stops":
                raise
        return self.end(pot)

    def end(self, pot: str) -> str:
        if self.ends in ("raises", "stops"):
            raise Cracked(f"{pot} cracked as it cooled")
        if self.ends == "writes":
            NestedNets.put(self.net, "Shelf", ["Shard"])
        return pot

    @staticmethod
    def place(pot: str) -> Placement:
        raise Cracked(f"no room on the shelf for {pot}")

    async def abandon(self, how: str = "timed_out") -> Failed:
        """Fire ``Dry`` and, once its function has begun, end its firing as ``how``
        says, out of time, past its deadline or cancelled: its function is abandoned.
        Its ``Failed``."""
        firing = await NetOperations.fire(self.net, "Dry")
        assert firing is not None
        assert await asyncio.to_thread(self.entered.wait, 5), "the function never began"
        if how == "timed_out":
            self.source.move_on(PAST_THE_LIMIT)
            await NetOperations.wait(self.net, [firing])
        elif how == "deadline_passed":
            self.source.move_on(DEADLINE)  # to its deadline, short of its real-time limit of ten minutes
            await NetOperations.wait(self.net, [firing])
        else:
            await NetOperations.cancel_in_flight(self.net)
        assert firing.outcome is not None and firing.outcome.kind == how
        [failed] = [event for event in self.net.drain_events() if isinstance(event, Failed)]
        assert failed.abandoned and [record.firing for record in AbandonedFunctions.of(self.net)] == [firing.id]
        return failed

    async def returned(self) -> FunctionReturned:
        """Open the kiln, wait for the function's end, and make a call on the net,
        which tells it: its ``FunctionReturned``."""
        self.open.set()
        await NetOperations.until_returned(self.net)
        await NetOperations.catch_up(self.net)
        [told] = [event for event in self.net.drain_events() if isinstance(event, FunctionReturned)]
        assert AbandonedFunctions.of(self.net) == ()
        return told


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == LOGGER and record.levelno >= logging.WARNING]


@pytest.mark.parametrize("how", ["timed_out", "cancelled"])
def test_a_function_on_a_thread_that_raises_once_abandoned_is_told_with_its_error(how: str):
    kiln = Kiln("raises")

    async def go():
        failed = await kiln.abandon(how)
        told = await kiln.returned()
        assert told == FunctionReturned(firing=1, transition="Dry", error="Cracked: Teapot cracked as it cooled")
        assert failed.kind == how and failed.put_back[0].place == "Rack", "its firing failed as before"
        assert kiln.net.place("Rack").tokens == ["Teapot"] and kiln.net.place("Shelf").tokens == []
        firing = await NetOperations.fire(kiln.net, "Dry")
        assert firing is not None, "the net launches again"
        [outcome] = await NetOperations.wait(kiln.net, [firing])
        assert outcome is not None and outcome.kind == "transition_function", "its function raises in time now"

    asyncio.run(go())


@pytest.mark.parametrize("how, why", [
    ("timed_out", "its firing ran out of time"), ("deadline_passed", "its firing passed its deadline"),
    ("cancelled", "its firing was cancelled"),
])
def test_its_error_is_logged_at_warning_level_as_it_ends_before_any_call_tells_it(
    caplog: pytest.LogCaptureFixture, how: str, why: str,
):
    """Why it was abandoned in the words a launch refused beside it gives."""
    kiln = Kiln("raises", deadline=how == "deadline_passed")

    async def go():
        await kiln.abandon(how)
        assert warnings_of(caplog) == []
        kiln.open.set()
        await NetOperations.until_returned(kiln.net)
        [logged] = warnings_of(caplog)
        assert logged.levelno == logging.WARNING
        assert logged.getMessage() == (
            f"the function of firing 1 of transition 'Dry' of net '#{kiln.net.net_id}', abandoned when {why}, raised "
            f"after its firing had failed, and nothing it did lands: Cracked: Teapot cracked as it cooled"
        )
        assert logged.exc_info is not None and isinstance(logged.exc_info[1], Cracked), "with its traceback"
        assert [record.firing for record in AbandonedFunctions.of(kiln.net)] == [1], "no call has told it yet"
        await NetOperations.catch_up(kiln.net)
        assert len(warnings_of(caplog)) == 1, "told once, logged once"

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        asyncio.run(go())


def test_a_placement_function_that_raises_once_abandoned_is_told_by_its_own_error(caplog: pytest.LogCaptureFixture):
    kiln = Kiln("places")

    async def go():
        await kiln.abandon()
        told = await kiln.returned()
        assert told.error == "Cracked: no room on the shelf for Teapot"
        [logged] = warnings_of(caplog)
        assert logged.getMessage().endswith("nothing it did lands: Cracked: no room on the shelf for Teapot")

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        asyncio.run(go())


def test_a_refusal_it_raises_is_worded_and_kept_as_on_a_failed(caplog: pytest.LogCaptureFixture):
    """Its write into its own net is refused once its firing has ended; let go on out of
    it, the refusal is its error, kept on the event for a reader that names the net its
    own way, as on a ``Failed``, and left out of a copy."""
    kiln = Kiln("writes")

    async def go():
        failed = await kiln.abandon()
        told = await kiln.returned()
        assert told.error is not None and told.error.startswith("ReadOnlyError: ")
        assert f"net '#{kiln.net.net_id}'" in told.error
        assert (
            f"the abandoned transition function of firing {failed.firing} of transition 'Dry' asked for it, and its "
            f"firing ran out of time: " in told.error
        ), told.error
        kept = _Refusals.kept_on(told)
        assert isinstance(kept, ReadOnlyError) and kept._nets == (kiln.net,)
        assert kept.__traceback__ is None, "a twin, holding no traceback of the function"
        copied = copy.copy(told)
        assert copied == told and _Refusals.kept_on(copied) is None
        assert kiln.net.place("Shelf").tokens == [], "nothing it wrote landed"

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        asyncio.run(go())


def test_an_async_function_that_raises_on_its_way_out_is_told_with_its_error(caplog: pytest.LogCaptureFixture):
    kiln = Kiln("raises", run_async=True)

    async def go():
        await kiln.abandon()
        told = await kiln.returned()
        assert told == FunctionReturned(firing=1, transition="Dry", error="Cracked: Teapot cracked as it cooled")
        [logged] = warnings_of(caplog)
        assert logged.exc_info is not None and isinstance(logged.exc_info[1], Cracked)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        asyncio.run(go())


@pytest.mark.parametrize("ends, run_async", [("returns", False), ("returns", True), ("stops", True)],
                         ids=["a function on a thread that returns", "an async function that returns",
                              "an async function the library's stop ends"])
def test_a_late_return_that_went_well_has_no_error_and_logs_nothing(
    caplog: pytest.LogCaptureFixture, ends: str, run_async: bool,
):
    kiln = Kiln(ends, run_async=run_async)

    async def go():
        await kiln.abandon()
        told = await kiln.returned()
        assert told == FunctionReturned(firing=1, transition="Dry") and told.error is None
        assert kiln.net.place("Shelf").tokens == [], "its result went nowhere"

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        asyncio.run(go())
    assert warnings_of(caplog) == []


def test_a_function_its_thread_let_go_of_uncalled_has_no_error(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
):
    kiln = Kiln("raises")
    held = HeldStarts(monkeypatch)

    async def go():
        firing = await NetOperations.fire(kiln.net, "Dry")
        await held.at_the_gate()
        kiln.source.move_on(PAST_THE_LIMIT)
        [outcome] = await NetOperations.wait(kiln.net, [firing])
        assert outcome is not None and outcome.kind == "timed_out"
        held.open.set()
        told = await kiln.returned()
        assert told == FunctionReturned(firing=1, transition="Dry") and told.error is None
        assert not kiln.entered.is_set(), "the function never ran"

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        asyncio.run(go())
    assert warnings_of(caplog) == []
