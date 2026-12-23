"""A function that fails as the library ends its firing for time or cancels it, before
anything is abandoned, says so: the firing is told by the limit or the cancel, first in
time, as before, and its function's own failure goes on after it, ``"<the limit or the
cancel>; then its transition function failed: <its error>"``, or its placement
function failed, and is the limit's or the cancel's error's cause. So for an async
function the library stops, which raises something other than its cancellation as it
stops, also logged at warning level with its traceback, as an abandoned function's late
error is; and for a function on a thread that raises after a call has found its firing
out of time, or has set out to cancel it, and before the call abandons it, which is then
not abandoned, so no ``FunctionReturned`` could tell its error. One that raises once a
cancel has reached its firing was abandoned as it ran, and its ``FunctionReturned``
tells the error, not the cancel's cause. An async one whose task ended just before a
cancel or a call that finds its limit, not yet saying so, is told as when its task had
said so first, not abandoned: the cancel lands it first; and one whose task ends as the
cancel stops the nets around it is told after the cancel. One that stopped or returned
gives the limit's or the cancel's error no cause.

A function that ends past its real-time limit, or as the clock reads its net-time
deadline or later, and that raises, or whose placement function raises, is told alike
whenever a call looks: by the limit, its own failure after it and the limit error's
cause, as when the call looks first, the limit saying it failed late. One that returns
well past it is told by the limit alone, saying its result is refused. A run that lets
go of such a firing, landing nothing, tells it as a landing would.

What no firing catches (``SystemExit``, ``KeyboardInterrupt``, a ``BaseException`` of
the designer's own, a cancellation a function on a thread raises) fails a firing as
cancelled, told by itself, landed or let go of; after a limit or a cancel it is told as
any failure of the function's is, a placement function's as its own, and ends the firing
whatever tries remain.

Each function is gated on events: an async one waits until the library stops it, and
one on a thread is let go between the call's look and its abandonment. Time passes only
when a source moved by hand is moved."""

import asyncio
import datetime
import logging
import threading
from typing import Optional

import pytest

from petritype import (
    Arcs, Clock, DeadlinePassedError, ExecutionMode, Failed, Firing, FunctionReturned, LaterFailure, ManualTime, Net,
    NetOperations, Place, Placement, RunContext, Runner, SubnetPlace, TimedOutError, Timings, Transition, TryFailed,
)
from petritype.core.firings import Flights
from petritype.core.net_components import AbandonedFunctions, EncapsulatedNets, _Running

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
LIMIT = 0.03
PAST_THE_LIMIT = datetime.timedelta(seconds=1)
MINUTE = datetime.timedelta(minutes=1)
LOGGERS = ("petritype.core.firings", "petritype.core.net_components")
LIMITS = {"timed_out": TimedOutError, "deadline_passed": DeadlinePassedError}
LATE = {
    "raises": "its transition function failed: Cracked: Teapot cracked as it cooled",
    "places": "its placement function failed: Cracked: no room on the shelf for Teapot",
    "returns": None,
}
# What the limit error says became of a function that ended past it, by how it ended.
ENDED = {
    "raises": "it failed late", "places": "it failed late", "returns": "it ended late, and its result is refused",
}


class Cracked(Exception):
    """A pot that breaks as its firing is stopped."""


class Halt(BaseException):
    """A designer's own error that no firing catches."""


class Kiln:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack. ``Dry``'s function says it has
    begun, then, as a task, waits until the library stops it and ends as ``ends`` says:
    ``"raises"``; ``"halts"``, raising what no firing catches; ``"places"``, returning to
    a placement function that raises; ``"stops"``, letting the stop go on out of it; or
    ``"returns"``. On a thread it waits for ``open`` and raises. Its firing has a
    real-time limit, or, with ``deadline``, a net-time deadline five minutes on a
    simulated clock. Real time is ``source``, moved by hand."""

    def __init__(self, ends: str, run_async: bool = True, deadline: bool = False) -> None:
        self.ends = ends
        self.entered = threading.Event()
        self.open = threading.Event()
        self.threads: list[threading.Thread] = []
        self.source = ManualTime(NINE)
        limits: dict = {"real_time_limit": LIMIT} if not deadline else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * MINUTE),
        }
        self.net: Net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition(
                "Dry", self.dry_async if run_async else self.dry,
                placement_function=self.place if ends == "places" else None,
                inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")], **limits,
            ),
        ], record_events=True, exposed=True, clock=(
            Clock.simulated(NINE, rate=1, source=self.source) if deadline else Clock.real(self.source)
        ))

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
            if self.ends == "halts":
                raise Halt(f"{pot} halted as it was stopped") from None
        return pot

    @staticmethod
    def place(pot: str) -> Placement:
        raise Cracked(f"no room on the shelf for {pot}")

    async def stopped(self, how: str) -> Failed:
        """Fire ``Dry`` and, once its function has begun, end its firing as ``how``
        says, out of time, past its deadline or cancelled; its ``Failed``, with nothing
        abandoned. The firing is kept (``firing``)."""
        firing = await NetOperations.fire(self.net, "Dry")
        assert firing is not None
        self.firing = firing
        assert await asyncio.to_thread(self.entered.wait, 5), "the function never began"
        if how == "timed_out":
            self.source.move_on(PAST_THE_LIMIT)
            await NetOperations.wait(self.net, [firing])
        elif how == "deadline_passed":
            self.source.move_on(6 * MINUTE)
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


def cause_of(firing: Firing) -> BaseException:
    """The error the firing failed with: the cause of its outcome's ``TransitionFailedError``."""
    assert firing.outcome is not None and firing.outcome.error is not None
    cause = firing.outcome.error.__cause__
    assert cause is not None
    return cause


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name in LOGGERS and record.levelno >= logging.WARNING]


@pytest.mark.parametrize("how, why", [
    ("timed_out", "its firing ran out of time"), ("deadline_passed", "its firing passed its deadline"),
    ("cancelled", "its firing was cancelled"),
])
@pytest.mark.parametrize("ends, then", [
    ("raises", "its transition function failed: Cracked: Teapot cracked as it was stopped"),
    ("halts", "its transition function failed: Halt: Teapot halted as it was stopped"),
    ("places", "its placement function failed: Cracked: no room on the shelf for Teapot"),
], ids=["raises", "halts", "places"])
def test_an_async_function_that_raises_as_it_is_stopped_is_told_after_the_stop(
    caplog: pytest.LogCaptureFixture, how: str, why: str, ends: str, then: str,
):
    """What no firing catches, raised as the library stops the function, is told
    after the stop as any error of the function's is. Why it was stopped is logged in
    the words a launch refused beside an abandoned function gives."""
    kiln = Kiln(ends, deadline=how == "deadline_passed")

    async def go() -> None:
        failed = await kiln.stopped(how)
        assert failed.kind == how, "the kind told as before"
        assert failed.error.endswith(f"; then {then}")
        stop = cause_of(kiln.firing)
        error = then.split(": ", 1)[1]
        assert stop.__cause__ is not None and words(stop.__cause__) == error, (
            "the limit's or the cancel's cause, as for one that ended past it"
        )
        [logged] = warnings_of(caplog)
        assert logged.getMessage() == (
            f"the function of firing 1 of transition 'Dry' of net '#{kiln.net.net_id}', stopped when {why}, raised as "
            f"it stopped, and nothing it did lands: {error}"
        )
        assert logged.exc_info is not None and logged.exc_info[1] is stop.__cause__, "with its traceback"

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
    assert cause_of(kiln.firing).__cause__ is None, "no failure of its own to be the cause"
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
    assert failed.error.split("; then ")[0].endswith("ran out of its real_time_limit of 0.03 s: it failed late")
    assert warnings_of(caplog) == [], "told on its firing's failure, as a failure in time is"


def test_a_function_on_a_thread_that_raises_as_its_cancel_is_made_is_told_after_the_cancel(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
):
    """A cancel of what is in flight has landed what had returned; the function raises
    and ends before the cancel reaches its firing, which is cancelled whatever it came
    to, as before, its error told after the cancel."""
    kiln = Kiln("raises", run_async=False)
    cancel = Flights.cancel

    async def after_what_had_returned_landed(flights, handed):
        kiln.open.set()
        [thread] = kiln.threads
        thread.join(5)
        assert not thread.is_alive(), "the function ended"
        return await cancel(flights, handed)

    monkeypatch.setattr(Flights, "cancel", staticmethod(after_what_had_returned_landed))

    async def go() -> Failed:
        return await kiln.stopped("cancelled")

    with caplog.at_level(logging.WARNING):
        failed = asyncio.run(go())
    assert failed.error == (
        "CancelledError: the firing was cancelled before it landed; then its transition function failed: Cracked: "
        "Teapot cracked as it cooled"
    )
    stop = cause_of(kiln.firing)
    assert isinstance(stop.__cause__, Cracked), "the cancel's cause, as a limit's"
    assert warnings_of(caplog) == []


def test_a_function_on_a_thread_that_raises_as_its_cancel_goes_on_is_told_on_its_return(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
):
    """A cancel of what is in flight has landed what had returned and reached the
    firing, whose function still ran; the function raises and ends as the cancel goes
    on, before the firing's holds are released. It was abandoned as it ran, so it is
    told on its return, and logged, never lost: the firing is cancelled alone, and its
    ``FunctionReturned`` carries the error."""
    kiln = Kiln("raises", run_async=False)
    release = EncapsulatedNets.release
    gated: list[bool] = []

    def as_the_cancel_goes_on(firing_ids):
        if not gated:
            gated.append(True)
            kiln.open.set()
            [thread] = kiln.threads
            thread.join(5)
            assert not thread.is_alive(), "the function ended"
        return release(firing_ids)

    async def go() -> list:
        firing = await NetOperations.fire(kiln.net, "Dry")
        assert firing is not None
        assert await asyncio.to_thread(kiln.entered.wait, 5), "the function never began"
        monkeypatch.setattr(EncapsulatedNets, "release", staticmethod(as_the_cancel_goes_on))
        [cancelled] = await NetOperations.cancel_in_flight(kiln.net)
        assert cancelled is firing and gated
        assert cause_of(firing).__cause__ is None, "it ended once abandoned: its error is its return's"
        await NetOperations.catch_up(kiln.net)
        return kiln.net.drain_events()

    with caplog.at_level(logging.WARNING):
        told = asyncio.run(go())
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.abandoned) == ("cancelled", True)
    assert failed.error == "CancelledError: the firing was cancelled before it landed"
    [returned] = [event for event in told if isinstance(event, FunctionReturned)]
    assert returned.error == "Cracked: Teapot cracked as it cooled", "its error, on its return"
    [logged] = warnings_of(caplog)
    assert "abandoned when its firing was cancelled, raised after its firing had failed" in logged.getMessage()
    assert AbandonedFunctions.of(kiln.net) == () and kiln.net.place("Rack").tokens == ["Teapot"]


@pytest.mark.parametrize("said_first", [False, True])
def test_an_async_function_that_ended_before_a_cancel_looks_lands_first_and_is_not_abandoned(
    caplog: pytest.LogCaptureFixture, said_first: bool,
):
    """An async function raises and its task ends, and a cancel of what is in flight
    comes, before or after the task's own call to say so: its task has ended, so it is
    not abandoned, and the cancel lands it first, as what has returned, its own failure
    in time. Before the task said so it was told after the cancel."""
    async def go() -> list:
        entered, go_on, ending = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def dry(pot: str) -> str:
            entered.set()
            await go_on.wait()
            ending.set()  # the test goes on once this step, which raises, is over
            raise Cracked(f"{pot} cracked as it cooled")

        net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition("Dry", dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")]),
        ], record_events=True, exposed=True)
        firing = await NetOperations.fire(net, "Dry")
        assert firing is not None and firing._flight is not None
        flight = firing._flight
        await entered.wait()
        go_on.set()
        await ending.wait()
        assert flight.task is not None and flight.task.done() and flight.done is None, (
            "its task ended, and has not yet said so"
        )
        if said_first:
            await asyncio.wait({flight.task})  # done already: the loop turns once, its done callback first
            assert flight.done is not None
        assert await NetOperations.cancel_in_flight(net) == [firing], "it had ended, and landed first"
        assert firing.outcome is not None and isinstance(cause_of(firing), Cracked)
        await NetOperations.catch_up(net)
        assert net.place("Rack").tokens == ["Teapot"]
        return net.drain_events()

    with caplog.at_level(logging.WARNING):
        told = asyncio.run(go())
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.error, failed.abandoned) == (
        "transition_function", "Cracked: Teapot cracked as it cooled", False,
    )
    assert not any(isinstance(event, FunctionReturned) for event in told), "nothing ran on"
    assert warnings_of(caplog) == [], "told on its firing's failure, as a failure in time is"


def test_an_async_function_that_ends_as_the_cancel_stops_the_nets_around_it_is_told_after_the_cancel(
    caplog: pytest.LogCaptureFixture,
):
    """An async function in a subnet raises as a cancel of what is in flight stops the
    task of the net around it, after the cancel landed what had ended and before it
    reaches the subnet: its task has ended, so it is not abandoned, and its error is
    told after the cancel, as a function on a thread's that ended then is."""
    async def go() -> tuple[Firing, list]:
        began, entered, go_on = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def slow(x: int) -> int:
            began.set()
            await asyncio.Event().wait()
            return x

        async def dry(pot: str) -> str:
            entered.set()
            await go_on.wait()
            raise Cracked(f"{pot} cracked as it cooled")

        inner = NetOperations.build([
            Place("Rack", str, ["Teapot"], port=True), Place("Shelf", str, port=True),
            Transition("Dry", dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")]),
        ], template="Kiln", record_events=True, exposed=True)
        outer = NetOperations.build([
            Place("In", int, [1]), Place("Out", int), SubnetPlace("Kiln", inner),
            Transition("Slow", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("x", "Out")]),
        ])
        await NetOperations.fire(outer, "Slow")
        firing = await NetOperations.fire(inner, "Dry")
        assert firing is not None and firing._flight is not None and firing._flight.task is not None
        await began.wait()
        await entered.wait()
        task = firing._flight.task
        go_on.set()  # it goes on at the cancel's first turn of the loop, as it stops ``Slow``
        cancelled = await NetOperations.cancel_in_flight(outer)
        assert task.done() and firing in cancelled
        assert isinstance(cause_of(firing).__cause__, Cracked), "the cancel's cause"
        assert inner.place("Rack").tokens == ["Teapot"]
        return firing, inner.drain_events()

    with caplog.at_level(logging.WARNING):
        _firing, told = asyncio.run(go())
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.abandoned) == ("cancelled", False)
    assert failed.error == (
        "CancelledError: the firing was cancelled before it landed; then its transition function failed: Cracked: "
        "Teapot cracked as it cooled"
    )
    assert not any(isinstance(event, FunctionReturned) for event in told), "nothing ran on"
    assert warnings_of(caplog) == [], "told on its firing's failure, as a failure in time is"


@pytest.mark.parametrize("limit", list(LIMITS))
@pytest.mark.parametrize("ends", ["raises", "returns", "is_cancelled"])
def test_an_async_function_that_ended_before_a_call_finds_its_limit_is_told_as_one_that_ended_and_not_abandoned(
    caplog: pytest.LogCaptureFixture, limit: str, ends: str,
):
    """An async function ends before its limit, raising, returning or its task cancelled
    by the program, and before the task's own call to say so has come, a call finds its
    firing past its limit: its task has ended, so it is not abandoned, and it is told as
    when the task had said so first, by the readings its task took as it ended: in time,
    its error, its landing, or its own cancellation. It was told abandoned, its error
    only on its ``FunctionReturned``; then by the limit, as late, the readings taken as
    the task said so."""
    async def told(said_first: bool) -> tuple:
        entered, go_on, ending = asyncio.Event(), asyncio.Event(), asyncio.Event()
        source = ManualTime(NINE)

        async def dry(pot: str) -> str:
            entered.set()
            await go_on.wait()
            ending.set()  # the test goes on once this step, which ends the task, is over
            if ends == "raises":
                raise Cracked(f"{pot} cracked as it cooled")
            return pot

        limits: dict = {"real_time_limit": LIMIT} if limit == "timed_out" else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * MINUTE),
        }
        net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition("Dry", dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")],
                       **limits),
        ], record_events=True, exposed=True, clock=(
            Clock.real(source) if limit == "timed_out" else Clock.simulated(NINE, rate=1, source=source)
        ))
        firing = await NetOperations.fire(net, "Dry")
        assert firing is not None and firing._flight is not None
        flight = firing._flight
        await entered.wait()
        if ends == "is_cancelled":
            assert flight.task is not None
            flight.task.cancel()
            await asyncio.sleep(0)  # the task's step that ends it runs first
        else:
            go_on.set()
            await ending.wait()
        assert flight.task is not None and flight.task.done() and flight.done is None, (
            "its task ended, and has not yet said so"
        )
        source.move_on(PAST_THE_LIMIT if limit == "timed_out" else 6 * MINUTE)
        if said_first:
            await asyncio.sleep(0)  # the task's own call to say so comes
            assert flight.done is not None
        await NetOperations.catch_up(net)
        assert firing.outcome is not None
        await NetOperations.catch_up(net)
        events = net.drain_events()
        assert not any(isinstance(event, FunctionReturned) for event in events), "nothing ran on"
        assert AbandonedFunctions.of(net) == ()
        failed = [event for event in events if isinstance(event, Failed)]
        if firing.outcome.landed:
            assert failed == [] and net.place("Shelf").tokens == ["Teapot"]
            return ("landed",)
        [one] = failed
        assert net.place("Rack").tokens == ["Teapot"]
        cause = cause_of(firing)
        return (one.kind, one.error, one.abandoned, words(cause), repr(cause.__cause__))

    with caplog.at_level(logging.WARNING):
        in_the_window = asyncio.run(told(said_first=False))
        said_so_first = asyncio.run(told(said_first=True))
    if ends == "returns":
        assert in_the_window == ("landed",), "it returned in time"
    else:
        kind, error, abandoned, cause, its_cause = in_the_window
        assert not abandoned, "its task had ended"
        if ends == "is_cancelled":
            assert (kind, error) == ("cancelled", "CancelledError: the transition function's task was cancelled")
        else:
            assert (kind, error, cause, its_cause) == (
                "transition_function", "Cracked: Teapot cracked as it cooled", "Cracked: Teapot cracked as it cooled",
                "None",
            ), "it failed in time, its own failure"
    assert in_the_window == said_so_first, "told alike whenever the call looks"
    assert warnings_of(caplog) == [], "told on its firing's failure, as a failure in time is"


@pytest.mark.parametrize("mode", list(ExecutionMode))
@pytest.mark.parametrize("ends, then", [
    ("raises", "its transition function failed: Cracked: Teapot cracked as it was stopped"),
    ("places", "its placement function failed: Cracked: no room on the shelf for Teapot"),
    ("stops", None), ("returns", None),
], ids=["raises", "places", "stops", "returns"])
def test_a_run_cancelled_cancels_its_async_function_and_tells_what_it_raised_as_it_stopped_after(
    caplog: pytest.LogCaptureFixture, mode: ExecutionMode, ends: str, then: Optional[str],
):
    """A run cancelled from outside stops the async function in flight, as a cancel of
    what is in flight does: the firing is cancelled, what the function raised as it
    stopped told after the cancel and logged, and one that stopped or returned as it was
    stopped is told by the cancel alone."""
    kiln = Kiln(ends)

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net=kiln.net, mode=mode)))
        assert await asyncio.to_thread(kiln.entered.wait, 5), "the function never began"
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run

    with caplog.at_level(logging.WARNING):
        asyncio.run(go())
    [failed] = [event for event in kiln.net.drain_events() if isinstance(event, Failed)]
    cancel = (
        "CancelledError: the firing was cancelled before it landed: its async function was stopped, and nothing runs on"
    )
    assert (failed.kind, failed.abandoned) == ("cancelled", False)
    assert failed.error == (cancel if then is None else f"{cancel}; then {then}")
    logged = warnings_of(caplog)
    if then is None:
        assert logged == []
    else:
        [record] = logged
        assert record.getMessage() == (
            f"the function of firing 1 of transition 'Dry' of net '#{kiln.net.net_id}', stopped when its firing was "
            f"cancelled, raised as it stopped, and nothing it did lands: {then.split(': ', 1)[1]}"
        )
    assert kiln.net.place("Rack").tokens == ["Teapot"] and AbandonedFunctions.of(kiln.net) == ()


class Cooling:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack, ``Dry`` run as ``runs`` says,
    ``"thread"``, ``"async"`` or ``"inline"``, with ``tries``, and its function ending
    past ``limit``: its real-time limit, 0.03 s on a real-time clock, or its net-time
    deadline, five minutes on a simulated clock, both read from ``source``, moved by
    hand. The function ends as ``ends`` says: ``"raises"``; ``"places"``, its placement
    function raising; or ``"returns"``. On a thread it says it has begun and waits for
    ``open`` while the test moves the time on; inline or async it moves the time on
    itself as it ends."""

    def __init__(self, runs: str, limit: str, ends: str, tries: int = 1) -> None:
        self.runs, self.ends = runs, ends
        self.source = ManualTime(NINE)
        self.past = PAST_THE_LIMIT if limit == "timed_out" else 6 * MINUTE
        self.entered, self.open = threading.Event(), threading.Event()
        self.threads: list[threading.Thread] = []
        limits: dict = {"real_time_limit": LIMIT} if limit == "timed_out" else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * MINUTE),
        }
        if tries > 1:
            limits.update(tries=tries, wait_between_tries=Timings.after(datetime.timedelta(0)))
        self.net: Net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition(
                "Dry", self.cool_async if runs == "async" else self.cool, inline=runs == "inline",
                placement_function=self.place if ends == "places" else None,
                inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")], **limits,
            ),
        ], record_events=True, exposed=True, clock=(
            Clock.real(self.source) if limit == "timed_out" else Clock.simulated(NINE, rate=1, source=self.source)
        ))

    def cool(self, pot: str) -> str:
        if self.runs == "thread":
            self.threads.append(threading.current_thread())
            self.entered.set()
            assert self.open.wait(5), "the test never opened the kiln"
        else:
            self.source.move_on(self.past)
        if self.ends == "raises":
            raise Cracked(f"{pot} cracked as it cooled")
        return pot

    async def cool_async(self, pot: str) -> str:
        return self.cool(pot)

    @staticmethod
    def place(pot: str) -> Placement:
        raise Cracked(f"no room on the shelf for {pot}")

    async def ended(self, lands: bool = True) -> Firing:
        """Fire ``Dry`` and, once its function has ended past its limit, no call on the
        net having looked meanwhile, land it; or, unless ``lands``, let go of it as a
        run that ends does, landing nothing (``Flights.drop``)."""
        firing = await NetOperations.fire(self.net, "Dry")
        assert firing is not None
        if self.runs == "thread":
            assert await asyncio.to_thread(self.entered.wait, 5), "the function never began"
            self.source.move_on(self.past)
            self.open.set()
            [thread] = self.threads
            await asyncio.to_thread(thread.join, 5)
            assert not thread.is_alive(), "the function ended"
        elif self.runs == "async":
            await NetOperations.until_returned(self.net)
        assert (firing.outcome is None) == (self.runs != "inline"), "an inline one lands as it launches"
        if lands:
            await NetOperations.catch_up(self.net)
        else:
            flight = firing._flight
            assert flight is not None and flight.done is not None, "it ended, and nothing landed it"
            Flights.drop(flight)
        return firing

    def told(self, firing: Firing) -> tuple:
        """What the firing was told as: its outcome's kind, its ``Failed``'s kind, error
        and whether anything was abandoned, the limit error the outcome has as its cause
        and that error's own cause. The teapot is back on the rack."""
        outcome = firing.outcome
        assert outcome is not None and outcome.error is not None
        cause = outcome.error.__cause__
        assert cause is not None
        [failed] = [event for event in self.net.drain_events() if isinstance(event, Failed)]
        assert self.net.place("Rack").tokens == ["Teapot"] and self.net.place("Shelf").tokens == []
        return outcome.kind, failed.kind, failed.error, failed.abandoned, cause, cause.__cause__


@pytest.mark.parametrize("runs", ["thread", "async", "inline"])
@pytest.mark.parametrize("limit", list(LIMITS))
@pytest.mark.parametrize("ends", list(LATE))
def test_a_function_that_ends_past_its_limit_is_told_by_the_limit_then_its_own_failure(
    runs: str, limit: str, ends: str,
):
    cooling = Cooling(runs, limit, ends)
    firing = asyncio.run(cooling.ended())
    kind, failed_kind, error, abandoned, cause, its_cause = cooling.told(firing)
    assert (kind, failed_kind, abandoned) == (limit, limit, False), "the limit sets the kind"
    assert isinstance(cause, LIMITS[limit]) and str(cause).endswith(f": {ENDED[ends]}"), "what is true of it"
    later = LATE[ends]
    assert firing.outcome is not None and firing.outcome.error is not None
    if later is None:
        assert error == words(cause) and its_cause is None, "a return past its limit is told by the limit alone"
        assert firing.outcome.error.later is None
    else:
        assert error == f"{words(cause)}; then {later}", "its own failure after the limit"
        assert isinstance(its_cause, Cracked) and later.endswith(words(its_cause)), "and the limit error's cause"
        kept = firing.outcome.error.later
        assert kept is not None and kept.error is its_cause, "and the outcome's later failure"
        assert kept.kind == ("placement_function" if ends == "places" else "transition_function")
    assert AbandonedFunctions.of(cooling.net) == ()


@pytest.mark.parametrize("runs", ["thread", "async"])
@pytest.mark.parametrize("limit", list(LIMITS))
@pytest.mark.parametrize("ends", list(LATE))
def test_a_firing_let_go_of_once_its_function_ended_past_its_limit_is_told_as_a_landing_tells_it(
    runs: str, limit: str, ends: str,
):
    """A run that ends lets go of a firing whose function has ended past its limit,
    landing nothing (``Flights.drop``): it is told by the limit, then the function's own
    failure, exactly as a landing tells it, where it was told by that failure alone, or
    as cancelled for a function that returned."""
    landed = Cooling(runs, limit, ends)
    told_landed = landed.told(asyncio.run(landed.ended()))
    let_go = Cooling(runs, limit, ends)
    told_let_go = let_go.told(asyncio.run(let_go.ended(lands=False)))
    assert told_let_go[:2] == (limit, limit), "the limit sets the kind"
    assert (*told_let_go[:4], str(told_let_go[4]), repr(told_let_go[5])) == (
        *told_landed[:4], str(told_landed[4]), repr(told_landed[5]),
    )
    assert AbandonedFunctions.of(let_go.net) == ()


@pytest.mark.parametrize("limit", list(LIMITS))
def test_a_function_on_a_thread_that_raises_past_its_limit_is_told_alike_whenever_a_call_looks(
    limit: str, monkeypatch: pytest.MonkeyPatch,
):
    """Once landed after its function ended; once found past its limit by a call while
    it still ran, the function then ending before the call could abandon it."""
    after = Cooling("thread", limit, "raises")
    told_after = after.told(asyncio.run(after.ended()))

    before = Cooling("thread", limit, "raises")
    name = f"_{limit}"
    ends = getattr(NetOperations, name)

    def between_the_look_and_the_abandonment(transition, firing_ids, net, cancelled=False):
        before.open.set()
        [thread] = before.threads
        thread.join(5)
        assert not thread.is_alive(), "the function ended"
        return ends(transition, firing_ids, net, cancelled)

    monkeypatch.setattr(NetOperations, name, staticmethod(between_the_look_and_the_abandonment))

    async def looked_first() -> Firing:
        firing = await NetOperations.fire(before.net, "Dry")
        assert firing is not None
        assert await asyncio.to_thread(before.entered.wait, 5), "the function never began"
        before.source.move_on(before.past)
        await NetOperations.wait(before.net, [firing])
        return firing

    told_before = before.told(asyncio.run(looked_first()))
    kind, _failed_kind, error, _abandoned, cause, its_cause = told_after
    assert kind == limit and "; then its transition function failed: Cracked: Teapot cracked" in error
    assert str(cause).endswith(": it failed late")
    assert (*told_before[:4], str(told_before[4]), repr(told_before[5])) == (
        *told_after[:4], str(cause), repr(its_cause),
    )


def test_a_try_that_raises_past_its_limit_tells_both():
    cooling = Cooling("inline", "timed_out", "raises", tries=2)

    async def go() -> None:
        firing = await NetOperations.fire(cooling.net, "Dry")
        await NetOperations.catch_up(cooling.net)
        assert firing is not None and firing.outcome is not None and firing.try_number == 2

    asyncio.run(go())
    both = (
        "TimedOutError: firing 1 of transition 'Dry' ran out of its real_time_limit of 0.03 s: it failed late; then "
        "its transition function failed: Cracked: Teapot cracked as it cooled"
    )
    told = [(type(event).__name__, event.kind, event.error) for event in cooling.net.drain_events()
            if isinstance(event, (TryFailed, Failed))]
    assert told == [("TryFailed", "timed_out", both), ("Failed", "timed_out", both)]


# What no firing catches, raised by a function on a thread, by how it ends.
UNCAUGHT = {
    "exits": lambda pot: SystemExit(f"{pot}: the kiln was switched off"),
    "is_interrupted": lambda pot: KeyboardInterrupt(f"{pot}: the potter pressed ctrl-c"),
    "halts": lambda pot: Halt(f"{pot}: the potter halted the kiln"),
    "cancels_itself": lambda pot: asyncio.CancelledError(f"{pot}: the potter cancelled the firing"),
}


class Exiting:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack, ``Dry`` on a thread with
    ``tries``, its real-time limit 0.03 s, or ``limit`` its net-time deadline, five
    minutes on a simulated clock, both read from ``source``, moved by hand. Its function
    says it has begun, waits for ``open`` and raises what no firing catches, as
    ``ends`` says (``UNCAUGHT``), on its first call; a later call shelves the pot. With
    ``places``, it returns on its first call and its placement function raises."""

    def __init__(self, ends: str, limit: str = "timed_out", tries: int = 1, places: bool = False) -> None:
        self.ends, self.places = ends, places
        self.source = ManualTime(NINE)
        self.past = PAST_THE_LIMIT if limit == "timed_out" else 6 * MINUTE
        self.entered, self.open = threading.Event(), threading.Event()
        self.threads: list[threading.Thread] = []
        limits: dict = {"real_time_limit": LIMIT} if limit == "timed_out" else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * MINUTE),
        }
        if tries > 1:
            limits.update(tries=tries, wait_between_tries=Timings.after(datetime.timedelta(0)))
        self.net: Net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition("Dry", self.dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")],
                       placement_function=self.place if places else None, **limits),
        ], record_events=True, exposed=True, clock=(
            Clock.real(self.source) if limit == "timed_out" else Clock.simulated(NINE, rate=1, source=self.source)
        ))

    def dry(self, pot: str) -> str:
        self.threads.append(threading.current_thread())
        if len(self.threads) > 1:
            return pot
        self.entered.set()
        assert self.open.wait(5), "the test never opened the kiln"
        if self.places:
            return pot
        raise UNCAUGHT[self.ends](pot)

    def place(self, pot: str) -> Placement:
        if len(self.threads) == 1:
            raise UNCAUGHT[self.ends](pot)
        return Placement([("pot", pot)])

    def let_it_end(self) -> None:
        self.open.set()
        thread = self.threads[0]
        thread.join(5)
        assert not thread.is_alive(), "the function ended"

    async def fired(self) -> Firing:
        firing = await NetOperations.fire(self.net, "Dry")
        assert firing is not None
        assert await asyncio.to_thread(self.entered.wait, 5), "the function never began"
        return firing

    async def ended(self, path: str, monkeypatch: pytest.MonkeyPatch) -> Firing:
        """Fire ``Dry`` and end the firing by ``path``: ``"lands"`` or ``"let_go"`` once
        its function ended in time, landed or let go of as a run that ends does
        (``Flights.drop``); ``"lands_late"`` or ``"let_go_late"`` once it ended past its
        limit; ``"cancel"``, the function ending as a cancel of what is in flight has
        landed what had returned; ``"limit"``, the function ending once a call has found
        its firing past its limit, before the call abandons it."""
        firing = await self.fired()
        if path == "cancel":
            cancel = Flights.cancel

            async def after_what_had_returned_landed(flights, handed):
                self.let_it_end()
                return await cancel(flights, handed)

            monkeypatch.setattr(Flights, "cancel", staticmethod(after_what_had_returned_landed))
            await NetOperations.cancel_in_flight(self.net)
            return firing
        if path == "limit":
            name = "_timed_out" if self.past == PAST_THE_LIMIT else "_deadline_passed"
            ends = getattr(NetOperations, name)

            def between_the_look_and_the_abandonment(transition, firing_ids, net, cancelled=False):
                self.let_it_end()
                return ends(transition, firing_ids, net, cancelled)

            monkeypatch.setattr(NetOperations, name, staticmethod(between_the_look_and_the_abandonment))
            self.source.move_on(self.past)
            await NetOperations.wait(self.net, [firing])
            return firing
        if path.endswith("_late"):
            self.source.move_on(self.past)
        self.let_it_end()
        if path.startswith("lands"):
            await NetOperations.catch_up(self.net)
        else:
            flight = firing._flight
            assert flight is not None and flight.done is not None, "it ended, and nothing landed it"
            Flights.drop(flight)
        return firing

    def told(self, firing: Firing) -> tuple[str, str, str, BaseException]:
        """The firing's outcome kind, its ``Failed``'s kind and error, and the error its
        outcome has as its cause; nothing abandoned, nothing tried again, the teapot
        back on the rack."""
        outcome = firing.outcome
        assert outcome is not None and outcome.error is not None and outcome.error.__cause__ is not None
        told = self.net.drain_events()
        [failed] = [event for event in told if isinstance(event, Failed)]
        assert not any(isinstance(event, (TryFailed, FunctionReturned)) for event in told)
        assert not failed.abandoned and AbandonedFunctions.of(self.net) == ()
        assert self.net.place("Rack").tokens == ["Teapot"] and self.net.place("Shelf").tokens == []
        assert len(self.threads) == 1, "no other call"
        return outcome.kind or "", failed.kind, failed.error, outcome.error.__cause__


@pytest.mark.parametrize("ends", list(UNCAUGHT))
@pytest.mark.parametrize("path", ["lands", "let_go"])
def test_what_no_firing_catches_fails_its_firing_as_cancelled_told_by_itself_landed_or_let_go(
    ends: str, path: str, monkeypatch: pytest.MonkeyPatch,
):
    """A function on a thread that raises what no firing catches in time fails its
    firing as cancelled, told by that error, which is the outcome's cause, whether a call
    lands it or a run lets go of it unlanded; a cancellation in its own words too."""
    exiting = Exiting(ends)
    firing = asyncio.run(exiting.ended(path, monkeypatch))
    kind, failed_kind, error, cause = exiting.told(firing)
    assert (kind, failed_kind) == ("cancelled", "cancelled")
    assert error == words(cause) == words(UNCAUGHT[ends]("Teapot"))
    assert firing.outcome is not None and firing.outcome.error is not None and firing.outcome.error.later is None


@pytest.mark.parametrize("ends", list(UNCAUGHT))
def test_what_no_firing_catches_is_told_after_the_cancel_that_finds_it_ended(
    ends: str, monkeypatch: pytest.MonkeyPatch,
):
    """The function ends as a cancel goes on, before it reaches its firing: the cancel
    leads, what the function raised follows and is the cancel error's cause, as any
    error of the function's is. It was told nowhere."""
    exiting = Exiting(ends)
    firing = asyncio.run(exiting.ended("cancel", monkeypatch))
    kind, failed_kind, error, cause = exiting.told(firing)
    raised = cause.__cause__
    assert (kind, failed_kind) == ("cancelled", "cancelled")
    assert raised is not None and words(raised) == words(UNCAUGHT[ends]("Teapot")), "the cancel's cause"
    assert error == (
        f"CancelledError: the firing was cancelled before it landed; then its transition function failed: {words(raised)}"
    )
    assert firing.outcome is not None and firing.outcome.error is not None
    assert firing.outcome.error.later == LaterFailure("transition_function", raised)


@pytest.mark.parametrize("ends", list(UNCAUGHT))
@pytest.mark.parametrize("limit", list(LIMITS))
@pytest.mark.parametrize("path", ["limit", "lands_late", "let_go_late"])
def test_what_no_firing_catches_past_the_limit_is_told_after_it_whenever_a_call_looks(
    ends: str, limit: str, path: str, monkeypatch: pytest.MonkeyPatch,
):
    """The function raises past its limit: found as it ran, its call looking first, or
    landed or let go of once it ended. Each tells the limit, saying it failed late,
    then what it raised, the limit error's cause. Found as it ran, it was told by the
    limit alone, as a function that ended late with its result refused; landed or let go
    of, by what it raised alone, as cancelled."""
    exiting = Exiting(ends, limit)
    firing = asyncio.run(exiting.ended(path, monkeypatch))
    kind, failed_kind, error, cause = exiting.told(firing)
    raised = cause.__cause__
    assert (kind, failed_kind) == (limit, limit), "the limit sets the kind"
    assert isinstance(cause, LIMITS[limit]) and str(cause).endswith(": it failed late")
    assert raised is not None and words(raised) == words(UNCAUGHT[ends]("Teapot")), "the limit's cause"
    assert error == f"{words(cause)}; then its transition function failed: {words(raised)}"
    assert firing.outcome is not None and firing.outcome.error is not None
    assert firing.outcome.error.later == LaterFailure("transition_function", raised)


@pytest.mark.parametrize("path", ["limit", "lands_late"])
def test_what_no_firing_catches_past_the_limit_ends_the_firing_whatever_tries_remain(
    path: str, monkeypatch: pytest.MonkeyPatch,
):
    """Alone it fails the firing as cancelled whatever tries remain; told after the
    limit, the stricter ending wins: no try follows. Found as it ran, the firing was
    tried again, and the second try landed."""
    exiting = Exiting("exits", tries=2)

    async def go() -> Firing:
        firing = await exiting.ended(path, monkeypatch)
        await NetOperations.catch_up(exiting.net)
        return firing

    firing = asyncio.run(go())
    kind, _failed_kind, error, _cause = exiting.told(firing)
    assert kind == "timed_out" and error.endswith("; then its transition function failed: SystemExit: Teapot: the kiln "
                                                  "was switched off")
    assert firing.try_number == 1


@pytest.mark.parametrize("ends", list(UNCAUGHT))
@pytest.mark.parametrize("path, limit", [
    ("cancel", "cancelled"), ("limit", "timed_out"), ("lands_late", "timed_out"), ("let_go_late", "timed_out"),
    ("limit", "deadline_passed"), ("lands_late", "deadline_passed"),
])
def test_what_no_firing_catches_from_a_placement_function_is_told_as_its_own(
    ends: str, path: str, limit: str, monkeypatch: pytest.MonkeyPatch,
):
    """The transition function returns and its placement function raises what no firing
    catches, after a limit or as a cancel goes on: it follows them as the placement
    function's failure, as any error of the placement function's does. It was named the
    transition function's."""
    exiting = Exiting(ends, "deadline_passed" if limit == "deadline_passed" else "timed_out", places=True)
    firing = asyncio.run(exiting.ended(path, monkeypatch))
    kind, failed_kind, error, cause = exiting.told(firing)
    raised = cause.__cause__
    assert (kind, failed_kind) == (limit, limit)
    assert raised is not None and words(raised) == words(UNCAUGHT[ends]("Teapot")), "the limit's or the cancel's cause"
    first = "CancelledError: the firing was cancelled before it landed" if limit == "cancelled" else words(cause)
    assert error == f"{first}; then its placement function failed: {words(raised)}"
    assert firing.outcome is not None and firing.outcome.error is not None
    assert firing.outcome.error.later == LaterFailure("placement_function", raised)


@pytest.mark.parametrize("limit", list(LIMITS))
def test_what_no_firing_catches_from_an_inline_placement_function_past_the_limit_is_told_as_its_own(limit: str):
    """Inline, the error still leaves the call, its firing ended first."""
    source = ManualTime(NINE)

    def dry(pot: str) -> str:
        source.move_on(PAST_THE_LIMIT if limit == "timed_out" else 6 * MINUTE)
        return pot

    def place(pot: str) -> Placement:
        raise SystemExit(f"no room on the shelf for {pot}")

    limits: dict = {"real_time_limit": LIMIT} if limit == "timed_out" else {
        "real_time_limit": 600, "net_time_deadline": Timings.after(5 * MINUTE),
    }
    net = NetOperations.build([
        Place("Rack", str, ["Teapot"]), Place("Shelf", str),
        Transition("Dry", dry, inline=True, placement_function=place, inputs=[Arcs.take("pot", "Rack")],
                   outputs=[Arcs.output("pot", "Shelf")], **limits),
    ], record_events=True, exposed=True, clock=(
        Clock.real(source) if limit == "timed_out" else Clock.simulated(NINE, rate=1, source=source)
    ))

    async def go() -> None:
        with pytest.raises(SystemExit):  # caught, so that the test run goes on
            await NetOperations.fire(net, "Dry")

    asyncio.run(go())
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    assert failed.kind == limit
    assert failed.error.endswith(
        ": it failed late; then its placement function failed: SystemExit: no room on the shelf for Teapot"
    )
    assert net.place("Rack").tokens == ["Teapot"] and NetOperations.firings_in_flight(net) == ()


TASK_CANCELLED = "CancelledError: the transition function's task was cancelled"


@pytest.mark.parametrize("path", ["lands", "let_go", "run_cancelled"])
def test_a_task_the_program_cancelled_is_told_in_its_own_words_landed_or_let_go(path: str):
    """The program cancels an async function's task: its firing fails as cancelled,
    told by the task's cancellation, whether a call lands it, a run lets go of it
    unlanded, or a run cancelled as the task is lets go of it. Let go of, it was told by
    the cancel's own words, ``the firing was cancelled before it landed``."""
    async def go() -> tuple[Net, Firing]:
        tasks: list[asyncio.Task] = []
        entered = asyncio.Event()

        async def dry(pot: str) -> str:
            task = asyncio.current_task()
            assert task is not None
            tasks.append(task)
            entered.set()
            await asyncio.Event().wait()
            return pot

        net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition("Dry", dry, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")]),
        ], record_events=True, exposed=True)
        if path == "run_cancelled":
            run = asyncio.ensure_future(Runner.run(RunContext(net=net)))
            await entered.wait()
            [handle] = [flight.handle for flight in net._live.values()]
            tasks[0].cancel()
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
            return net, handle
        firing = await NetOperations.fire(net, "Dry")
        assert firing is not None
        await entered.wait()
        [task] = tasks
        task.cancel()
        await NetOperations.until_returned(net)
        if path == "lands":
            await NetOperations.catch_up(net)
        else:
            flight = firing._flight
            assert flight is not None and flight.done is not None, "it ended, and nothing landed it"
            Flights.drop(flight)
        return net, firing

    net, firing = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.kind == "cancelled"
    assert words(cause_of(firing)) == TASK_CANCELLED
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    assert (failed.kind, failed.error, failed.abandoned) == ("cancelled", TASK_CANCELLED, False)
    assert net.place("Rack").tokens == ["Teapot"] and AbandonedFunctions.of(net) == ()


def holding_its_thread(monkeypatch: pytest.MonkeyPatch, threads: list[threading.Thread]) -> tuple:
    """Hold the thread a function of ``threads`` runs on where it has kept what it came
    to on its firing and is not yet marked returned (``_Running.finish``): ``kept`` is
    set there, and it goes on once ``go_on`` is."""
    kept, go_on = threading.Event(), threading.Event()
    finish = _Running.finish

    def held(running: _Running) -> None:
        if threading.current_thread() in threads:
            kept.set()
            assert go_on.wait(5), "the test never let the thread go on"
        finish(running)

    monkeypatch.setattr(_Running, "finish", held)
    return kept, go_on


def nothing_runs_on(net: Net, failed: Failed, told: list) -> None:
    """Its firing told nothing abandoned, no function is, and none is told returned."""
    assert not failed.abandoned and AbandonedFunctions.of(net) == ()
    assert not any(isinstance(event, FunctionReturned) for event in told)


@pytest.mark.parametrize("limit", list(LIMITS))
@pytest.mark.parametrize("path", ["lands", "let_go"])
def test_a_function_that_returned_past_its_limit_and_is_not_yet_marked_so_is_not_abandoned(
    limit: str, path: str, monkeypatch: pytest.MonkeyPatch,
):
    """A function on a thread returns past its limit and keeps its result on its
    firing; before its thread marks it returned, a call lands the firing, or a run lets
    go of it. It had returned: nothing is abandoned, and the limit says it ended late and
    its result is refused. It was abandoned, its record saying cancelled where a run let
    go, and the firing told abandoned, its function not returned."""
    cooling = Cooling("thread", limit, "returns")
    kept, go_on = holding_its_thread(monkeypatch, cooling.threads)

    async def go() -> tuple[Firing, list]:
        firing = await NetOperations.fire(cooling.net, "Dry")
        assert firing is not None
        assert await asyncio.to_thread(cooling.entered.wait, 5), "the function never began"
        cooling.source.move_on(cooling.past)
        cooling.open.set()
        assert await asyncio.to_thread(kept.wait, 5), "it never kept what it came to"
        flight = firing._flight
        assert flight is not None and flight.done is not None and flight.done[0], "it returned, kept on its firing"
        if path == "lands":
            await NetOperations.catch_up(cooling.net)
        else:
            Flights.drop(flight)
        assert AbandonedFunctions.of(cooling.net) == (), "nothing was abandoned, not even until it is marked returned"
        go_on.set()
        [thread] = cooling.threads
        await asyncio.to_thread(thread.join, 5)
        assert not thread.is_alive()
        await NetOperations.catch_up(cooling.net)
        return firing, cooling.net.drain_events()

    firing, told = asyncio.run(go())
    cause = cause_of(firing)
    assert firing.outcome is not None and firing.outcome.kind == limit
    assert isinstance(cause, LIMITS[limit]) and not cause.abandoned
    assert str(cause).endswith(": it ended late, and its result is refused")
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.error) == (limit, words(cause))
    nothing_runs_on(cooling.net, failed, told)


def test_a_function_that_raised_as_a_cancel_went_on_and_is_not_yet_marked_returned_is_not_abandoned(
    monkeypatch: pytest.MonkeyPatch,
):
    """A cancel of what is in flight has landed what had returned; the function raises
    and keeps its error on its firing, and before its thread marks it returned the
    cancel reaches the firing. It had ended: it is not abandoned, and its error follows
    the cancel. It was abandoned, and its return told with no error."""
    kiln = Kiln("raises", run_async=False)
    kept, go_on = holding_its_thread(monkeypatch, kiln.threads)
    cancel = Flights.cancel

    async def once_it_kept_its_error(flights, handed):
        kiln.open.set()
        assert await asyncio.to_thread(kept.wait, 5), "it never kept what it came to"
        return await cancel(flights, handed)

    monkeypatch.setattr(Flights, "cancel", staticmethod(once_it_kept_its_error))

    async def go() -> tuple[Firing, list]:
        firing = await NetOperations.fire(kiln.net, "Dry")
        assert firing is not None
        assert await asyncio.to_thread(kiln.entered.wait, 5), "the function never began"
        assert await NetOperations.cancel_in_flight(kiln.net) == [firing]
        assert AbandonedFunctions.of(kiln.net) == ()
        go_on.set()
        [thread] = kiln.threads
        await asyncio.to_thread(thread.join, 5)
        await NetOperations.catch_up(kiln.net)
        return firing, kiln.net.drain_events()

    firing, told = asyncio.run(go())
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.error) == (
        "cancelled",
        "CancelledError: the firing was cancelled before it landed; then its transition function failed: Cracked: "
        "Teapot cracked as it cooled",
    )
    assert isinstance(cause_of(firing).__cause__, Cracked), "the cancel's cause"
    nothing_runs_on(kiln.net, failed, told)
