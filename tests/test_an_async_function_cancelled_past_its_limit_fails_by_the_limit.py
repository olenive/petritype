"""An async transition function cancelled once its limit has passed, its task cancelled by
the program or its function raising its own cancellation, fails its firing by the limit,
the real-time one or a net-time deadline, the cancellation told after it and its cause:
as every other late ending, and as a call that looks between the two finds it. So its
transition is switched off where declared, and a run goes on. One cancelled before its
limit fails as cancelled, whenever a call looks. Whatever the limit, it is tried no more,
since a cancellation ends a firing whatever tries remain.

The library's own stopping of the task is no failure of the function's: a firing another
call lands while the library stops it fails by the limit alone, and is tried again.

A cancellation past the limit was told as ``cancelled``, the limit nowhere, its
transition left on, and it ended a run; a firing landed by one call while another
stopped its function was told as ``cancelled`` too.

Each function is gated on events, and time passes only when a source is moved by hand."""

import asyncio
import datetime
from typing import Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, Firing, FunctionReturned, Landed, ManualTime, Net, NetOperations,
    Place, RunContext, Runner, Switched, Timings, Transition, TransitionFailedError, TryFailed,
)
from petritype.core.firings import Flights

NINE = datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
WORDS = {
    "cancelled_with_words": "the page was closed",
    "cancelled_bare": "the transition function's task was cancelled",
    "raises_its_own": "it gave up",
}
PATHS = ["catch_up", "said_first", "wait", "cancel_in_flight", "run_lets_go"]
LIMIT_WORDS = {
    "timed_out": "TimedOutError: firing 1 of transition 'Fetch' ran out of its real_time_limit of 5 s",
    "deadline_passed": (
        "DeadlinePassedError: firing 1 of transition 'Fetch' had not landed by its net-time deadline, "
        "2026-12-22T09:00:05.000Z"
    ),
}


async def one_turn() -> None:
    """Let every callback the loop has already scheduled run, a task's done callback
    among them, and no more."""
    loop = asyncio.get_running_loop()
    turned = loop.create_future()
    loop.call_soon(turned.set_result, None)
    await turned


class Site:
    """``Pages -(Fetch)-> Read``, one page, and ``Notes -(File)-> Filed``, inline, which
    waits for the net to have ``Fetch`` switched off, by its guard. ``Fetch`` is async,
    waits for ``go_on`` or a cancel, and says ``ending`` as it ends; its limit is 5 s, of
    real time or on the net's clock, which moves with ``source``."""

    def __init__(self, limit: str = "timed_out", **transition) -> None:
        self.entered, self.go_on, self.ending = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.source = ManualTime(NINE)
        self.calls = 0
        limits: dict = {"real_time_limit": 5} if limit == "timed_out" else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * SECOND),
        }
        self.net = NetOperations.build([
            Place("Pages", str, ["home"]), Place("Read", str), Place("Notes", str, ["a"]), Place("Filed", str),
            Transition("Fetch", self.fetch, inputs=[Arcs.take("page", "Pages")],
                       outputs=[Arcs.output("page", "Read")], **limits, **transition),
            Transition("File", self.file, inputs=[Arcs.take("note", "Notes")],
                       outputs=[Arcs.output("note", "Filed")], inline=True),
        ], record_events=True, exposed=True, clock=Clock.simulated(NINE, rate=1, source=self.source))

    async def fetch(self, page: str) -> str:
        self.calls += 1
        self.entered.set()
        try:
            await self.go_on.wait()
        finally:
            self.ending.set()
        raise asyncio.CancelledError("it gave up")

    @staticmethod
    def file(note: str) -> str:
        return note

    def failed(self) -> list[Failed]:
        return [event for event in self.events if isinstance(event, Failed)]

    def drained(self) -> None:
        self.events = self.net.drain_events()

    def end(self, how: str, firing: Firing) -> None:
        """End the function's task as ``how`` says, at the task's next step."""
        assert firing._flight is not None and firing._flight.task is not None
        if how == "raises_its_own":
            self.go_on.set()
        elif how == "cancelled_with_words":
            firing._flight.task.cancel("the page was closed")
        else:
            firing._flight.task.cancel()


async def ended(site: Site, how: str, path: str, *, late: bool) -> tuple[Optional[str], str, Optional[BaseException]]:
    """``Fetch``'s function ends as ``how`` says, after its limit where ``late``, no call
    having looked, and before it else, the time past the limit as ``path`` looks: the
    kind and the error of its ``Failed``, and its outcome's cause."""
    net, run = site.net, None
    if path == "run_lets_go":
        run = asyncio.ensure_future(Runner.run(RunContext(net=net)))
        await site.entered.wait()
        [flight] = net._live.values()
        firing = flight.handle
    else:
        fired = await NetOperations.fire(net, "Fetch")
        assert fired is not None and fired._flight is not None
        firing, flight = fired, fired._flight
        await site.entered.wait()
    if late:
        site.source.move_on(6 * SECOND)
    site.end(how, firing)
    await site.ending.wait()
    if not late:
        site.source.move_on(6 * SECOND)
    if run is not None:
        run.cancel()  # its clean-up lets go of the firing, which nobody landed
        with pytest.raises(asyncio.CancelledError):
            await run
    elif path == "said_first":
        await one_turn()
        assert flight.done is not None, "its task's done callback ran"
        await NetOperations.catch_up(net)
    elif path == "wait":
        await NetOperations.wait(net, [firing])
    elif path == "cancel_in_flight":
        await NetOperations.cancel_in_flight(net)
    else:
        await NetOperations.catch_up(net)
    site.drained()
    assert net.place("Pages").tokens == ["home"]
    [failed] = site.failed()
    assert not any(isinstance(event, FunctionReturned) for event in site.events), "nothing was abandoned"
    assert firing.outcome is not None and isinstance(firing.outcome.error, TransitionFailedError)
    assert firing.outcome.kind == failed.kind
    return failed.kind, failed.error, firing.outcome.error.__cause__


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("limit", list(LIMIT_WORDS))
@pytest.mark.parametrize("how", list(WORDS))
def test_past_its_limit_it_fails_by_the_limit_the_cancellation_told_after_it(how: str, limit: str, path: str):
    async def go() -> None:
        site = Site(limit, switched_off_when_failed=True)
        kind, error, cause = await ended(site, how, path, late=True)
        assert (kind, error) == (limit, (
            f"{LIMIT_WORDS[limit]}: it failed late; then its transition function failed: CancelledError: {WORDS[how]}"
        ))
        assert cause is not None and isinstance(cause.__cause__, asyncio.CancelledError)
        assert str(cause.__cause__) == WORDS[how]
        assert "Fetch" in site.net.switched_off
        assert [event.switched_on for event in site.events if isinstance(event, Switched)] == [False]

    asyncio.run(go())


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("limit", list(LIMIT_WORDS))
@pytest.mark.parametrize("how", list(WORDS))
def test_before_its_limit_it_fails_as_cancelled_however_late_a_call_looks(how: str, limit: str, path: str):
    async def go() -> None:
        site = Site(limit, switched_off_when_failed=True)
        kind, error, _cause = await ended(site, how, path, late=False)
        assert (kind, error) == ("cancelled", f"CancelledError: {WORDS[how]}")
        assert "Fetch" not in site.net.switched_off

    asyncio.run(go())


@pytest.mark.parametrize("switched_off", [True, False])
@pytest.mark.parametrize("mode", list(ExecutionMode))
@pytest.mark.parametrize("how", list(WORDS))
def test_a_run_goes_on_past_it_where_its_failure_switches_its_transition_off(
    how: str, mode: ExecutionMode, switched_off: bool,
):
    """Its function ends as the time moves past its limit, before the run looks: the run
    fires on, or, with no switch-off, ends with the limit's error."""
    async def go() -> None:
        site = Site(switched_off_when_failed=switched_off, priority=1)
        run = asyncio.ensure_future(Runner.run(RunContext(net=site.net, mode=mode, threads=1)))
        await site.entered.wait()
        [flight] = [each for each in site.net._live.values() if each.transition.name == "Fetch"]
        site.source.move_on(6 * SECOND)
        site.end(how, flight.handle)
        if switched_off:
            summary = await run
            assert summary.quiesced
            assert site.net.place("Filed").tokens == ["a"] and "Fetch" in site.net.switched_off
        else:
            with pytest.raises(TransitionFailedError) as raised:
                await run
            assert type(raised.value.__cause__).__name__ == "TimedOutError"
        site.drained()
        [failed] = site.failed()
        assert failed.kind == "timed_out" and failed.error.endswith(f"CancelledError: {WORDS[how]}")

    asyncio.run(go())


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("how", list(WORDS))
def test_it_is_tried_no_more_whatever_tries_remain(how: str, path: str):
    async def go() -> None:
        site = Site(tries=3)
        kind, _error, _cause = await ended(site, how, path, late=True)
        assert kind == "timed_out" and site.calls == 1
        assert not any(isinstance(event, TryFailed) for event in site.events)

    asyncio.run(go())


def test_a_loop_found_closed_past_the_limit_fails_its_firing_by_the_limit():
    """Its loop closes with its task unfinished, and the next call looks past its limit,
    which its function never returned by."""
    site = None
    loop = asyncio.new_event_loop()
    try:
        async def begin() -> Site:
            site = Site(switched_off_when_failed=True)
            await NetOperations.fire(site.net, "Fetch")
            await site.entered.wait()
            return site

        site = loop.run_until_complete(begin())
    finally:
        loop.close()
    site.source.move_on(6 * SECOND)
    asyncio.run(NetOperations.catch_up(site.net))
    site.drained()
    [failed] = site.failed()
    assert failed.kind == "timed_out" and failed.error.endswith(
        "it failed late; then its transition function failed: CancelledError: the event loop its transition function "
        "ran on closed before it returned"
    )
    assert "Fetch" in site.net.switched_off


def a_call_while_another_waits(monkeypatch: pytest.MonkeyPatch, look) -> None:
    """While the first call that stops a task gives it its turn, the task ends, and then
    ``look`` runs, another call's say."""
    wait, looked = asyncio.wait, []

    async def waits(tasks, **given):
        if given.get("timeout") != 0 or looked:
            return await wait(tasks, **given)
        looked.append(True)
        ended = await wait(tasks)
        await look()
        return ended

    monkeypatch.setattr("petritype.core.firings.asyncio.wait", waits)


@pytest.mark.parametrize("tries", [1, 2])
@pytest.mark.parametrize("others", ["one", "two"])
def test_landed_by_one_call_while_another_stops_it_it_fails_by_the_limit_alone(
    tries: int, others: str, monkeypatch: pytest.MonkeyPatch,
):
    """One call finds the limit passed and stops the function; while it waits for the
    task's turn, others look, the first of which lands the firing. It fails by the limit, the
    function's own cancellation told nowhere, since the library cancelled its task; where a
    try remains it is tried again, and the call that stopped it leaves that try alone."""
    async def go() -> None:
        site = Site(switched_off_when_failed=True, tries=tries, **(
            {"wait_between_tries": Timings.after(datetime.timedelta(0))} if tries > 1 else {}
        ))
        net = site.net
        firing = await NetOperations.fire(net, "Fetch")
        assert firing is not None
        await site.entered.wait()
        site.source.move_on(6 * SECOND)

        async def look() -> None:
            for _ in range(1 if others == "one" else 2):
                await NetOperations.catch_up(net)

        a_call_while_another_waits(monkeypatch, look)
        await NetOperations.catch_up(net)
        monkeypatch.undo()
        site.drained()
        told = [event for event in site.events if isinstance(event, (Failed, TryFailed, Landed))]
        limit = f"{LIMIT_WORDS['timed_out']}: its async function was stopped, and nothing runs on"
        if tries == 1:
            assert [(type(event), event.kind, event.error) for event in told] == [(Failed, "timed_out", limit)]
            assert "Fetch" in net.switched_off
        else:
            assert [(type(event), event.kind, event.error) for event in told] == [(TryFailed, "timed_out", limit)]
            assert firing.outcome is None and firing.try_number == 2, "its second try is in flight"
            assert firing._flight is not None and firing._flight.done is None
            assert not firing._flight.firing_ids.timed_out and not firing._flight.firing_ids.ended
            await NetOperations.cancel_in_flight(net)
            assert firing.outcome is not None and firing.outcome.kind == "cancelled"
        assert Flights.in_flight(net) == []

    asyncio.run(go())


def test_what_it_raised_as_it_was_stopped_is_told_and_logged_once_whichever_call_lands_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
):
    """The function raises an error of its own as one call stops it, and another call
    lands the firing: told after the limit, and logged once, as where the first call
    lands it."""
    async def go() -> None:
        entered, source = asyncio.Event(), ManualTime(NINE)

        async def fetch(page: str) -> str:
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                raise ValueError("the page would not close") from None
            return page

        net = NetOperations.build([
            Place("Pages", str, ["home"]), Place("Read", str),
            Transition("Fetch", fetch, inputs=[Arcs.take("page", "Pages")], outputs=[Arcs.output("page", "Read")],
                       real_time_limit=5),
        ], record_events=True, clock=Clock.real(source))
        await NetOperations.fire(net, "Fetch")
        await entered.wait()
        source.move_on(6 * SECOND)
        a_call_while_another_waits(monkeypatch, lambda: NetOperations.catch_up(net))
        await NetOperations.catch_up(net)
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert failed.kind == "timed_out" and failed.error == (
            f"{LIMIT_WORDS['timed_out']}: its async function was stopped, and nothing runs on; then its transition function failed: "
            f"ValueError: the page would not close"
        )

    asyncio.run(go())
    [record] = [each for each in caplog.records if "stopped when its firing ran out of time" in each.message]
    assert record.message.endswith("ValueError: the page would not close")


def test_the_programs_cancel_is_told_after_a_cancel_asked_though_not_yet_at_its_task(monkeypatch: pytest.MonkeyPatch):
    """A cancel is asked of a firing in a net and of one in the net inside it; while it
    gives the first its turn to stop, the program cancels the task of the second, and
    another call lands that one. The library had not stopped it, so its own
    cancellation is told after the cancel, and its cause."""
    async def go() -> None:
        around, site = Site(), Site()
        net = NetOperations.build([
            Place("In", str, ["home"]), Place("Out", str),
            Place("Sites", Net, [site.net], nested=True),
            Transition("Slow", around.fetch, inputs=[Arcs.take("page", "In")], outputs=[Arcs.output("page", "Out")]),
        ])
        await NetOperations.fire(net, "Slow")
        firing = await NetOperations.fire(site.net, "Fetch")
        assert firing is not None
        await around.entered.wait()
        await site.entered.wait()

        async def look() -> None:
            site.end("cancelled_with_words", firing)
            await site.ending.wait()
            await NetOperations.catch_up(site.net)

        a_call_while_another_waits(monkeypatch, look)
        await NetOperations.cancel_in_flight(net)
        assert firing.outcome is not None and firing.outcome.kind == "cancelled"
        cancel = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert cancel is not None and str(cancel) == "the firing was cancelled before it landed"
        assert str(cancel.__cause__) == "the page was closed"

    asyncio.run(go())


@pytest.mark.parametrize("late", [True, False])
def test_a_later_try_the_program_cancels_is_judged_on_its_own_after_one_the_library_stopped(late: bool):
    """The library stops the first try at its limit; the program cancels the second's
    task, past that try's limit or before it."""
    async def go() -> None:
        site = Site(tries=3, wait_between_tries=Timings.after(datetime.timedelta(0)))
        firing = await NetOperations.fire(site.net, "Fetch")
        assert firing is not None
        await site.entered.wait()
        site.source.move_on(6 * SECOND)
        site.entered.clear()
        await NetOperations.catch_up(site.net)  # it stops the first try, and launches the second
        await site.entered.wait()
        site.ending.clear()
        if late:
            site.source.move_on(6 * SECOND)
        site.end("cancelled_with_words", firing)
        await site.ending.wait()
        await NetOperations.catch_up(site.net)
        site.drained()
        [failed] = site.failed()
        assert site.calls == 2 and (failed.kind, failed.error) == ((
            "timed_out",
            f"{LIMIT_WORDS['timed_out']}: it failed late; then its transition function failed: "
            f"CancelledError: the page was closed",
        ) if late else ("cancelled", "CancelledError: the page was closed"))
        assert firing.outcome is not None and firing.outcome.kind == failed.kind

    asyncio.run(go())


def test_let_go_of_by_a_run_while_another_call_stops_it_it_fails_by_the_limit_alone(monkeypatch: pytest.MonkeyPatch):
    """One call stops the function past its limit, and as the task has ended a run that is
    cancelled lets go of the firing: it fails by the limit, as that call would fail it."""
    async def go() -> None:
        site = Site(switched_off_when_failed=True)
        firing = await NetOperations.fire(site.net, "Fetch")
        assert firing is not None and firing._flight is not None
        flight = firing._flight
        await site.entered.wait()
        site.source.move_on(6 * SECOND)

        async def look() -> None:  # what a run's cancel does with a firing whose task has ended
            Flights.ask_cancel(flight, keeps_first=True)
            await Flights.stop([flight])
            Flights.end_cancelled(flight)

        a_call_while_another_waits(monkeypatch, look)
        await NetOperations.catch_up(site.net)
        site.drained()
        [failed] = site.failed()
        assert (failed.kind, failed.error) == (
            "timed_out", f"{LIMIT_WORDS['timed_out']}: its async function was stopped, and nothing runs on",
        )
        assert "Fetch" in site.net.switched_off

    asyncio.run(go())


@pytest.mark.parametrize("begun", [True, False], ids=["begun", "not begun yet"])
@pytest.mark.parametrize("how", ["cancelled_with_words", "cancelled_bare"])
@pytest.mark.parametrize("limit", ["timed_out", "deadline_passed", None])
def test_a_cancellation_whose_task_has_had_no_turn_since_is_told_too(limit: Optional[str], how: str, begun: bool):
    """The program cancels the task and calls the net before the loop has given the task
    a turn, its limit passed, or, with none, to cancel what is in flight: the limit, or
    the cancel, leads, and the program's cancellation, in its own words, is told after it
    and is its cause. It was not told."""
    async def go() -> tuple[Failed, Optional[BaseException]]:
        site = Site(limit or "timed_out")
        firing = await NetOperations.fire(site.net, "Fetch")
        assert firing is not None
        if begun:
            await site.entered.wait()
        if limit is not None:
            site.source.move_on(6 * SECOND)
        site.end(how, firing)
        await (NetOperations.cancel_in_flight if limit is None else NetOperations.catch_up)(site.net)
        site.drained()
        [failed] = site.failed()
        assert not any(isinstance(event, FunctionReturned) for event in site.events), "nothing was abandoned"
        assert firing.outcome is not None and firing.outcome.error is not None
        return failed, firing.outcome.error.__cause__

    failed, cause = asyncio.run(go())
    assert failed.kind == (limit or "cancelled")
    assert failed.error.endswith(f"; then its transition function failed: CancelledError: {WORDS[how]}")
    if limit is not None:
        assert failed.error.startswith(LIMIT_WORDS[limit]) and cause is not None
        assert isinstance(cause.__cause__, asyncio.CancelledError) and str(cause.__cause__) == WORDS[how]


def test_a_function_that_goes_on_from_the_programs_cancel_is_stopped_at_its_limit():
    """It swallowed the cancel long before: the library's own ends it, and only the limit
    is told."""
    async def go() -> str:
        entered, gate, swallowed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def fetch(page: str) -> str:
            entered.set()
            try:
                await gate.wait()
            except asyncio.CancelledError:
                swallowed.set()
            await gate.wait()
            return page

        source = ManualTime(NINE)
        net = NetOperations.build([
            Place("Pages", str, ["home"]), Place("Read", str),
            Transition("Fetch", fetch, inputs=[Arcs.take("page", "Pages")], outputs=[Arcs.output("page", "Read")],
                       real_time_limit=5),
        ], record_events=True, exposed=True, clock=Clock.simulated(NINE, rate=1, source=source))
        firing = await NetOperations.fire(net, "Fetch")
        assert firing is not None and firing._flight is not None and firing._flight.task is not None
        await entered.wait()
        firing._flight.task.cancel("too slow")
        await swallowed.wait()
        source.move_on(6 * SECOND)
        await NetOperations.catch_up(net)
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert failed.kind == "timed_out" and not failed.abandoned
        return failed.error

    assert "then" not in asyncio.run(go())
